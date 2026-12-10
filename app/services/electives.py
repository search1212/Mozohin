"""Элективы: валидация, CRUD, каталог для потока."""

from __future__ import annotations

import logging

import aiosqlite

from app.config import settings
from app.db import repo
from app.db.db import default_cover_for
from app.services.common import shorten
from app.services.errors import ServiceError

log = logging.getLogger(__name__)

MAX_TITLE = 200
MAX_SHORT = 400
MAX_DESCRIPTION = 8000
MAX_IMAGE_URL = 500


def _as_bool(value: object) -> bool:
    if isinstance(value, str):
        return value.strip().lower() in {"1", "true", "yes", "on"}
    return bool(value)


def _validate_image_url(raw: object, title: str) -> str:
    url = str(raw or "").strip()
    if not url:
        return default_cover_for(title)
    if len(url) > MAX_IMAGE_URL:
        raise ServiceError("elective_image_invalid", "Ссылка на обложку слишком длинная")
    if not (url.startswith("/") or url.startswith("https://") or url.startswith("http://")):
        raise ServiceError(
            "elective_image_invalid",
            "Обложка должна начинаться с /static/... или https://...",
        )
    return url


def validate_elective(payload: dict, *, current: dict | None = None) -> dict:
    """Проверяет и нормализует поля электива."""
    merged = dict(current or {})
    merged.update(payload)

    title = (merged.get("title") or "").strip()
    if not 3 <= len(title) <= MAX_TITLE:
        raise ServiceError("elective_title_invalid", "Название электива: от 3 до 200 символов")

    description = (merged.get("description") or "").strip()
    if len(description) > MAX_DESCRIPTION:
        raise ServiceError("elective_description_invalid", "Описание длиннее 8000 символов")

    short = (merged.get("short_description") or "").strip()
    if not short and description:
        short = shorten(description)
    if len(short) > MAX_SHORT:
        short = shorten(short, MAX_SHORT)

    raw_image = merged.get("image_url")
    if "image_url" in payload and not str(payload.get("image_url") or "").strip():
        image_url = ""
    else:
        image_url = _validate_image_url(raw_image, title)

    try:
        capacity = int(merged.get("capacity", settings.default_capacity))
        min_capacity = int(merged.get("min_capacity", settings.default_min_capacity))
    except (TypeError, ValueError) as exc:
        raise ServiceError("elective_capacity_invalid", "Вместимость должна быть числом") from exc

    if not 1 <= capacity <= 500:
        raise ServiceError("elective_capacity_invalid", "Вместимость: от 1 до 500")
    if not 0 <= min_capacity <= capacity:
        raise ServiceError(
            "elective_min_capacity_invalid", "Минимальный набор: от 0 до вместимости"
        )

    try:
        sort_order = int(merged.get("sort_order", 0))
    except (TypeError, ValueError):
        sort_order = 0

    return {
        "title": title,
        "short_description": short,
        "description": description,
        "teacher": (merged.get("teacher") or "").strip(),
        "teacher_bio": (merged.get("teacher_bio") or "").strip(),
        "image_url": image_url,
        "capacity": capacity,
        "min_capacity": min_capacity,
        "is_active": int(_as_bool(merged.get("is_active", True))),
        "notes": (merged.get("notes") or "").strip(),
        "sort_order": sort_order,
    }


def normalize_links(links: list[dict]) -> list[dict]:
    """Приводит список привязок к виду [{stream_id, capacity}]."""
    result: list[dict] = []
    seen: set[int] = set()
    for link in links or []:
        try:
            stream_id = int(link.get("stream_id"))  # type: ignore[arg-type]
        except (TypeError, ValueError) as exc:
            raise ServiceError("link_invalid", "Некорректная привязка к потоку") from exc
        if stream_id in seen:
            continue
        seen.add(stream_id)
        capacity = link.get("capacity")
        if capacity in ("", None):
            capacity_value: int | None = None
        else:
            try:
                capacity_value = int(capacity)
            except (TypeError, ValueError) as exc:
                raise ServiceError("link_invalid", "Вместимость потока: целое число") from exc
            if not 1 <= capacity_value <= 500:
                raise ServiceError("link_invalid", "Вместимость потока: от 1 до 500")
        result.append({"stream_id": stream_id, "capacity": capacity_value})
    return result


async def create_elective(db: aiosqlite.Connection, payload: dict) -> dict:
    fields = validate_elective(payload)
    elective_id = await repo.create_elective(db, fields)
    links = normalize_links(payload.get("links") or [])
    if links:
        await repo.set_elective_streams(db, elective_id, links)
    elective = await repo.get_elective(db, elective_id)
    return elective or {}


async def update_elective(db: aiosqlite.Connection, elective_id: int, payload: dict) -> dict:
    current = await repo.get_elective(db, elective_id)
    if not current:
        raise ServiceError("elective_not_found", "Электив не найден", status=404)
    flat_current = {key: current[key] for key in current if key != "streams"}
    fields = validate_elective(payload, current=flat_current)
    await repo.update_elective(db, elective_id, fields)
    if "links" in payload and payload["links"] is not None:
        await repo.set_elective_streams(db, elective_id, normalize_links(payload["links"]))
    elective = await repo.get_elective(db, elective_id)
    return elective or {}


async def delete_elective(db: aiosqlite.Connection, elective_id: int) -> None:
    elective = await repo.get_elective(db, elective_id)
    if not elective:
        raise ServiceError("elective_not_found", "Электив не найден", status=404)
    if await repo.elective_assignments_count(
        db, elective_id
    ) or await repo.elective_choices_count(db, elective_id):
        raise ServiceError(
            "elective_in_use",
            "Электив уже выбран студентами или есть в распределении — скройте его вместо удаления",
            status=409,
        )
    await repo.delete_elective(db, elective_id)


async def catalog_for_stream(
    db: aiosqlite.Connection,
    stream_id: int,
    *,
    campaign_id: int | None = None,
    campaign_status: str | None = None,
) -> list[dict]:
    """Каталог активных элективов потока для формы выбора."""
    electives = await repo.electives_for_stream(
        db,
        stream_id,
        active_only=True,
        campaign_id=campaign_id,
        campaign_status=campaign_status,
    )
    for elective in electives:
        elective["remaining"] = max(0, int(elective["limit"]) - int(elective["enrolled"]))
    return electives


async def serialize_for_admin(
    db: aiosqlite.Connection,
    *,
    campaign_id: int | None = None,
    campaign_status: str | None = None,
) -> list[dict]:
    electives = await repo.list_electives(
        db, campaign_id=campaign_id, campaign_status=campaign_status
    )
    for elective in electives:
        elective["is_active"] = bool(elective["is_active"])
        elective["stream_ids"] = [link["stream_id"] for link in elective["streams"]]
    return electives
