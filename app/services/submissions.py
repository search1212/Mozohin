"""Заявки студентов: валидация выбора и сериализация."""

from __future__ import annotations

import logging

import aiosqlite

from app.config import settings
from app.db import repo
from app.services import electives as electives_service
from app.services.common import normalize_name, validate_name
from app.services.errors import ServiceError

log = logging.getLogger(__name__)


def serialize_submission(submission: dict) -> dict:
    return {
        "id": int(submission["id"]),
        "full_name": submission["full_name"],
        "stream": {
            "id": int(submission["stream_id"]),
            "code": submission["stream_code"],
            "title": submission.get("stream_title", ""),
        },
        "priorities": submission.get("priorities", []),
        "created_at": int(submission["created_at"]),
        "updated_at": int(submission["updated_at"]),
    }


async def _open_campaign(db: aiosqlite.Connection) -> dict:
    from app.services import campaigns

    campaign = await campaigns.get_current(db)
    if not campaign:
        raise ServiceError("campaign_missing", "Кампания выбора ещё не создана", status=409)
    if campaign["status"] != "open":
        raise ServiceError("campaign_closed", "Кампания закрыта", status=409)
    return campaign


async def _validate_choices(
    db: aiosqlite.Connection, stream_id: int, elective_ids: list[int]
) -> None:
    if len(elective_ids) != settings.max_choices:
        raise ServiceError(
            "choices_invalid",
            f"Нужно выбрать ровно {settings.max_choices} разных электива",
        )
    if len(set(elective_ids)) != len(elective_ids):
        raise ServiceError("choices_invalid", "Элективы в приоритетах не должны повторяться")

    available = {
        int(elective["id"])
        for elective in await electives_service.catalog_for_stream(db, stream_id)
    }
    missing = [elective_id for elective_id in elective_ids if elective_id not in available]
    if missing:
        raise ServiceError(
            "elective_unavailable", "Электив недоступен для вашего потока", status=400
        )


async def submit(
    db: aiosqlite.Connection, *, stream_id: int, full_name: str, elective_ids: list[int]
) -> tuple[dict, bool]:
    campaign = await _open_campaign(db)
    stream = await repo.get_stream(db, stream_id)
    if not stream or not stream["is_active"]:
        raise ServiceError("stream_required", "Выберите группу")

    try:
        clean_name = validate_name(full_name)
    except ValueError as exc:
        raise ServiceError("name_invalid", "Укажите ФИО полностью") from exc

    await _validate_choices(db, stream_id, elective_ids)

    submission_id, created = await repo.upsert_submission(
        db,
        campaign_id=int(campaign["id"]),
        stream_id=stream_id,
        full_name=clean_name,
        normalized_name=normalize_name(clean_name),
    )
    await repo.set_priorities(db, submission_id, elective_ids)
    payload = await repo.submission_payload(db, submission_id)
    if not payload:
        raise ServiceError("submission_failed", "Не удалось сохранить заявку", status=500)
    return serialize_submission(payload), created


async def update_priorities(
    db: aiosqlite.Connection, submission_id: int, elective_ids: list[int]
) -> dict:
    await _open_campaign(db)
    submission = await repo.get_submission(db, submission_id)
    if not submission:
        raise ServiceError("submission_not_found", "Заявка не найдена", status=404)
    await _validate_choices(db, int(submission["stream_id"]), elective_ids)
    await repo.set_priorities(db, submission_id, elective_ids)
    payload = await repo.submission_payload(db, submission_id)
    if not payload:
        raise ServiceError("submission_not_found", "Заявка не найдена", status=404)
    return serialize_submission(payload)


async def get_for_student(db: aiosqlite.Connection, submission_id: int) -> dict | None:
    payload = await repo.submission_payload(db, submission_id)
    return serialize_submission(payload) if payload else None


async def student_result(db: aiosqlite.Connection, submission_id: int) -> dict | None:
    assignment = await repo.get_assignment(db, submission_id)
    if not assignment:
        return None
    elective = (
        await repo.get_elective(db, int(assignment["elective_id"]))
        if assignment["elective_id"]
        else None
    )
    return {
        "status": assignment["status"],
        "priority": assignment["priority"],
        "is_manual": bool(assignment["is_manual"]),
        "elective": (
            {
                "id": int(elective["id"]),
                "title": elective["title"],
                "teacher": elective["teacher"],
            }
            if elective
            else None
        ),
    }
