"""Импорт элективов из свободного текста: модель или локальная эвристика."""

from __future__ import annotations

import json
import logging
import re

import aiosqlite

from app.ai import client as ai_client
from app.config import settings
from app.db import repo
from app.db.db import default_cover_for
from app.services import electives as electives_service
from app.services.common import shorten
from app.services.errors import ServiceError

log = logging.getLogger(__name__)

HEADING = re.compile(r"^\s*(\d{1,2})[.)]\s+(\S.*)$")
TEACHER_LINE = re.compile(r"^\s*Преподаватель\s*[—:-]\s*(.+)$")
TOPICS_MARKER = "Основные темы курса"
SPECIAL_MARKERS = ("только для кафедры", "академическ", "задолженност")

SYSTEM_PROMPT = (
    "Ты помощник деканата. Разбираешь текст с описаниями элективных дисциплин "
    "в строгий JSON. Ничего не выдумывай: только то, что есть в тексте. "
    "Ответ — валидный JSON без пояснений и без markdown."
)

USER_PROMPT_TEMPLATE = """Разбери текст на список элективов.

Верни объект:
{{
  "electives": [
    {{
      "title": "название электива",
      "short_description": "1-2 предложения для карточки",
      "description": "полное описание, темы списком через \\n",
      "teacher": "ФИО преподавателя или пустая строка",
      "teacher_bio": "описание преподавателя или пустая строка",
      "capacity": 20,
      "min_capacity": 0,
      "is_active": true,
      "notes": ""
    }}
  ]
}}

Правила:
- title — только название дисциплины, без номера.
- capacity — число из текста, если оно указано, иначе {capacity}.
- min_capacity — {min_capacity}, если не сказано иное.
- Если электив предназначен только для узкой группы (кафедра, задолженности, по списку куратора),
  поставь is_active = false и объясни причину в notes.
- description — абзацы и темы из исходного текста, без выдуманных фактов.

Текст:
{text}
"""


def _clean_block(text: str) -> str:
    lines = [line.rstrip() for line in text.splitlines()]
    while lines and not lines[0].strip():
        lines.pop(0)
    while lines and not lines[-1].strip():
        lines.pop()
    return "\n".join(lines)


def heuristic_parse(text: str) -> list[dict]:
    """Локальный разбор без модели: заголовки вида «1. Название»."""
    items: list[dict] = []
    current: list[str] = []
    chapters: list[list[str]] = []

    for line in text.splitlines():
        match = HEADING.match(line)
        if match and current:
            chapters.append(current)
            current = [line]
        else:
            current.append(line)
    if current:
        chapters.append(current)

    for chapter in chapters:
        heading_match = HEADING.match(chapter[0] if chapter else "")
        if not heading_match:
            continue
        title = heading_match.group(2).strip()
        body_lines: list[str] = []
        teacher = ""
        bio_lines: list[str] = []
        after_teacher = False
        for line in chapter[1:]:
            teacher_match = TEACHER_LINE.match(line)
            if teacher_match:
                teacher = teacher_match.group(1).strip().rstrip(".")
                after_teacher = True
                continue
            if after_teacher:
                bio_lines.append(line)
            else:
                body_lines.append(line)

        description = _clean_block("\n".join(body_lines))
        teacher_bio = _clean_block("\n".join(bio_lines))
        notes = ""
        is_active = True
        lowered = (title + " " + description).lower()
        if any(marker in lowered for marker in SPECIAL_MARKERS):
            is_active = False
            notes = "Служебный электив: набор ведёт кафедра по отдельному списку."
        items.append(
            {
                "title": title,
                "short_description": shorten(description),
                "description": description,
                "teacher": teacher,
                "teacher_bio": teacher_bio,
                "capacity": settings.default_capacity,
                "min_capacity": settings.default_min_capacity,
                "is_active": is_active,
                "notes": notes,
            }
        )
    return items


def _extract_json(raw: str) -> dict:
    text = raw.strip()
    if text.startswith("```"):
        text = re.sub(r"^```[a-zA-Z]*\n?", "", text)
        text = re.sub(r"\n?```$", "", text)
    start = text.find("{")
    end = text.rfind("}")
    if start == -1 or end == -1 or end <= start:
        raise ValueError("в ответе нет JSON-объекта")
    return json.loads(text[start : end + 1])


def normalize_items(raw_items: list[dict]) -> list[dict]:
    """Приводит ответ модели к полям импорта."""
    result: list[dict] = []
    for item in raw_items:
        title = str(item.get("title") or "").strip()
        if not title:
            continue
        description = str(item.get("description") or "").strip()
        try:
            capacity = int(item.get("capacity") or settings.default_capacity)
        except (TypeError, ValueError):
            capacity = settings.default_capacity
        capacity = max(1, min(capacity, 500))
        try:
            raw_min = item.get("min_capacity")
            min_capacity = (
                settings.default_min_capacity if raw_min in (None, "") else int(raw_min)
            )
        except (TypeError, ValueError):
            min_capacity = settings.default_min_capacity
        result.append(
            {
                "title": title,
                "short_description": str(
                    item.get("short_description") or shorten(description)
                ).strip(),
                "description": description,
                "teacher": str(item.get("teacher") or "").strip(),
                "teacher_bio": str(item.get("teacher_bio") or "").strip(),
                "image_url": str(item.get("image_url") or default_cover_for(title)).strip(),
                "capacity": capacity,
                "min_capacity": max(0, min(min_capacity, capacity)),
                "is_active": bool(item.get("is_active", True)),
                "notes": str(item.get("notes") or "").strip(),
            }
        )
    return result


async def preview(text: str) -> dict:
    """Разбирает текст, но ничего не сохраняет в каталог."""
    if len(text.strip()) < 20:
        raise ServiceError("import_text_too_short", "Вставьте текст с описанием элективов")

    source = "heuristic"
    model = ""
    raw_response = ""
    items: list[dict] = []

    if settings.ai_enabled:
        messages = [
            {"role": "system", "content": SYSTEM_PROMPT},
            {
                "role": "user",
                "content": USER_PROMPT_TEMPLATE.format(
                    capacity=settings.default_capacity,
                    min_capacity=settings.default_min_capacity,
                    text=text,
                ),
            },
        ]
        try:
            raw_response, model = await ai_client.complete(messages)
            parsed = _extract_json(raw_response)
            raw_items = parsed.get("electives") if isinstance(parsed, dict) else None
            if isinstance(raw_items, list) and raw_items:
                items = normalize_items(raw_items)
                source = "model"
        except (ai_client.AIUnavailable, ValueError, json.JSONDecodeError) as exc:
            log.warning("ИИ-разбор не удался, использую эвристику: %s", exc)

    if not items:
        items = normalize_items(heuristic_parse(text))
        model = ""

    if not items:
        raise ServiceError(
            "import_empty", "Не удалось выделить элективы: проверьте нумерацию заголовков"
        )

    return {
        "source": source,
        "model": model,
        "items": items,
        "raw_response": raw_response,
    }


async def preview_and_store(db: aiosqlite.Connection, text: str) -> dict:
    """Разбор с сохранением журнала импорта."""
    result = await preview(text)
    batch_id = await repo.save_import_batch(
        db,
        source_text=text,
        model=result["model"],
        raw_response=result["raw_response"],
    )
    result.pop("raw_response", None)
    result["batch_id"] = batch_id
    return result


async def save_items(
    db: aiosqlite.Connection,
    *,
    items: list[dict],
    stream_ids: list[int],
    batch_id: int | None = None,
) -> dict:
    """Создаёт элективы и привязки. Дубликаты по названию пропускаются."""
    if not items:
        raise ServiceError("import_empty", "Нет элективов для сохранения")

    existing_titles: set[str] = set()
    for elective in await repo.list_electives(db):
        existing_titles.add(elective["title"].strip().lower())

    created: list[int] = []
    skipped: list[dict] = []
    for item in items:
        title = str(item.get("title") or "").strip()
        if title.lower() in existing_titles:
            skipped.append({"title": title, "reason": "duplicate"})
            continue
        try:
            fields = electives_service.validate_elective(item)
        except ServiceError as exc:
            skipped.append({"title": title, "reason": exc.code})
            continue
        elective_id = await repo.create_elective(db, fields)
        if stream_ids:
            await repo.set_elective_streams(
                db, elective_id, [{"stream_id": sid, "capacity": None} for sid in stream_ids]
            )
        existing_titles.add(title.lower())
        created.append(elective_id)

    if batch_id:
        batch = await repo.get_import_batch(db, batch_id)
        if batch and not batch["raw_response"]:
            await db.execute(
                "UPDATE import_batches SET model = ?, raw_response = ? WHERE id = ?",
                (batch["model"], json.dumps(items, ensure_ascii=False), batch_id),
            )
            await db.commit()

    return {"created": len(created), "elective_ids": created, "skipped": skipped}
