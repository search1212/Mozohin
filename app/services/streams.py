"""Работа с потоками: разбор кода группы, проверка и сериализация."""

from __future__ import annotations

import logging
import re

import aiosqlite

from app.db import repo
from app.db.seed import course_number
from app.services.errors import ServiceError

log = logging.getLogger(__name__)

CODE_PATTERN = re.compile(r"^(\d{2,4})-([A-Za-zА-Яа-яЁё]{1,8})$")
GROUP_PATTERN = re.compile(r"^(\d{2,4}-[A-Za-zА-Яа-яЁё]{1,8})(?:-(\d{1,2}))?$")


def parse_stream_code(code: str) -> tuple[int, str]:
    """Разбирает `23-ИСбо` в (год поступления, программа)."""
    normalized = (code or "").strip()
    match = CODE_PATTERN.match(normalized)
    if not match:
        raise ServiceError("stream_code_invalid", "Код группы должен быть вида 23-ИСбо")
    raw_year, program = match.groups()
    year = int(raw_year)
    if len(raw_year) == 2:
        year += 2000
    if not 2000 <= year <= 2100:
        raise ServiceError("stream_code_invalid", "Год поступления вне диапазона")
    return year, program


def split_group_code(code: str) -> tuple[str, int | None]:
    """Разбирает группу студента `23-ИСбо-1` в (шифр потока, номер группы).

    Номер группы (подгруппы) не влияет на поток и квоты, но показывается студенту.
    """
    normalized = (code or "").strip()
    match = GROUP_PATTERN.match(normalized)
    if not match:
        raise ServiceError(
            "group_code_invalid",
            "Группа должна быть в формате 23-ИСбо-1",
        )
    base, raw_group = match.groups()
    group = int(raw_group) if raw_group else None
    if group is not None and not 1 <= group <= 99:
        raise ServiceError("group_code_invalid", "Номер группы должен быть от 1 до 99")
    return base, group


def serialize_stream(stream: dict, *, now_ts: int | None = None) -> dict:
    """Добавляет вычисленный курс и подпись для интерфейса."""
    data = dict(stream)
    data["course"] = course_number(int(stream["entry_year"]), now_ts)
    data["is_active"] = bool(stream["is_active"])
    data["label"] = f"{stream['code']} · {data['course']} курс"
    return data


async def list_streams(
    db: aiosqlite.Connection, *, active_only: bool = False, now_ts: int | None = None
) -> list[dict]:
    streams = await repo.list_streams(db, active_only=active_only)
    return [serialize_stream(stream, now_ts=now_ts) for stream in streams]


async def create_stream(db: aiosqlite.Connection, payload: dict) -> dict:
    code = (payload.get("code") or "").strip()
    entry_year, program = parse_stream_code(code)
    if await repo.get_stream_by_code(db, code):
        raise ServiceError("stream_exists", "Поток с таким кодом уже есть", status=409)
    stream_id = await repo.create_stream(
        db,
        code=code,
        entry_year=entry_year,
        program=program,
        title=(payload.get("title") or "").strip(),
        is_active=bool(payload.get("is_active", True)),
    )
    stream = await repo.get_stream(db, stream_id)
    return serialize_stream(stream or {})


async def update_stream(db: aiosqlite.Connection, stream_id: int, payload: dict) -> dict:
    stream = await repo.get_stream(db, stream_id)
    if not stream:
        raise ServiceError("stream_not_found", "Поток не найден", status=404)

    fields: dict = {}
    if "code" in payload:
        code = (payload.get("code") or "").strip()
        entry_year, program = parse_stream_code(code)
        existing = await repo.get_stream_by_code(db, code)
        if existing and int(existing["id"]) != stream_id:
            raise ServiceError("stream_exists", "Поток с таким кодом уже есть", status=409)
        fields.update(code=code, entry_year=entry_year, program=program)
    if "title" in payload:
        fields["title"] = (payload.get("title") or "").strip()
    if "is_active" in payload:
        fields["is_active"] = int(bool(payload["is_active"]))

    await repo.update_stream(db, stream_id, fields)
    updated = await repo.get_stream(db, stream_id)
    return serialize_stream(updated or {})


async def delete_stream(db: aiosqlite.Connection, stream_id: int) -> None:
    stream = await repo.get_stream(db, stream_id)
    if not stream:
        raise ServiceError("stream_not_found", "Поток не найден", status=404)
    if await repo.stream_submissions_count(db, stream_id):
        raise ServiceError(
            "stream_in_use", "У потока есть заявки — деактивируйте его вместо удаления", status=409
        )
    await repo.delete_stream(db, stream_id)
