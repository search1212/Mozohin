"""Заявки студентов: вход по ФИО и группе, проверка выбора, сериализация."""

from __future__ import annotations

import logging

import aiosqlite

from app.db import repo
from app.db.seed import course_number
from app.services import electives as electives_service
from app.services import streams as streams_service
from app.services.common import normalize_name, validate_name
from app.services.errors import ServiceError

log = logging.getLogger(__name__)


def serialize_submission(submission: dict) -> dict:
    entry_year = submission.get("stream_entry_year")
    priorities = submission.get("priorities", [])
    return {
        "id": int(submission["id"]),
        "campaign_id": int(submission["campaign_id"]),
        "full_name": submission["full_name"],
        "group_code": submission.get("group_code") or submission["stream_code"],
        "stream": {
            "id": int(submission["stream_id"]),
            "code": submission["stream_code"],
            "title": submission.get("stream_title", ""),
            "course": course_number(int(entry_year)) if entry_year is not None else None,
        },
        "priorities": priorities,
        "elective": (
            {
                "id": int(priorities[0]["elective_id"]),
                "title": priorities[0]["title"],
            }
            if priorities
            else None
        ),
        "created_at": int(submission["created_at"]),
        "updated_at": int(submission["updated_at"]),
    }


async def _resolve_stream(
    db: aiosqlite.Connection,
    *,
    stream_id: int | None,
    group_code: str | None,
) -> tuple[dict | None, int | None]:
    """Находит поток по группе вида `23-ИСбо-1` или по id.

    Возвращает (поток, номер группы). Номер группы нужен только для отображения.
    """
    if group_code:
        base, group = streams_service.split_group_code(group_code)
        stream = await repo.get_stream_by_code(db, base)
        if not stream:
            lowered = base.lower()
            stream = next(
                (
                    item
                    for item in await repo.list_streams(db)
                    if item["code"].lower() == lowered
                ),
                None,
            )
        return stream, group
    if stream_id:
        return await repo.get_stream(db, stream_id), None
    return None, None


async def _open_campaign(db: aiosqlite.Connection) -> dict:
    from app.services import campaigns

    campaign = await campaigns.get_current(db)
    if not campaign:
        raise ServiceError("campaign_missing", "Кампания выбора ещё не создана", status=409)
    if campaign["status"] != "open":
        raise ServiceError("campaign_closed", "Кампания закрыта", status=409)
    return campaign


def _single_choice(elective_ids: list[int]) -> int:
    if len(elective_ids) != 1:
        raise ServiceError("choices_invalid", "Выберите ровно один электив")
    return int(elective_ids[0])


async def _validate_choice(
    db: aiosqlite.Connection,
    *,
    campaign_id: int,
    stream_id: int,
    elective_id: int,
    exclude_submission_id: int | None = None,
) -> tuple[int, int | None]:
    """Проверяет доступность электива и свободное место.

    Возвращает (лимит, поток_для_учёта_мест): None — квота общая для всех потоков.
    """
    available = {
        int(elective["id"])
        for elective in await electives_service.catalog_for_stream(
            db, stream_id, campaign_id=campaign_id, campaign_status="open"
        )
    }
    if elective_id not in available:
        raise ServiceError(
            "elective_unavailable", "Электив недоступен для вашего потока", status=400
        )

    info = await repo.capacity_info(db, elective_id, stream_id)
    if not info:
        raise ServiceError(
            "elective_unavailable", "Электив недоступен для вашего потока", status=400
        )
    limit, stream_scoped = info
    scope = stream_id if stream_scoped else None
    used = await repo.choice_count(
        db,
        campaign_id,
        elective_id,
        stream_id=scope,
        exclude_submission_id=exclude_submission_id,
    )
    if used >= limit:
        raise ServiceError("elective_full", "На элективе закончились свободные места", status=409)
    return limit, scope


async def find_for_student(
    db: aiosqlite.Connection,
    *,
    campaign_id: int,
    stream_id: int,
    full_name: str,
    moodle_user_id: int | None = None,
) -> dict | None:
    """Ищет существующую заявку студента в указанной кампании."""
    try:
        clean_name = validate_name(full_name)
    except ValueError:
        return None
    existing = await repo.find_submission(
        db,
        campaign_id=campaign_id,
        stream_id=stream_id,
        normalized_name=normalize_name(clean_name),
        moodle_user_id=moodle_user_id,
    )
    if not existing:
        return None
    payload = await repo.submission_payload(db, int(existing["id"]))
    return serialize_submission(payload) if payload else None


async def submit(
    db: aiosqlite.Connection,
    *,
    stream_id: int | None,
    full_name: str,
    elective_ids: list[int],
    course: int | None = None,
    group_code: str | None = None,
    moodle_user_id: int | None = None,
    moodle_username: str = "",
) -> tuple[dict, bool]:
    campaign = await _open_campaign(db)
    stream, group = await _resolve_stream(db, stream_id=stream_id, group_code=group_code)
    if not stream or not stream["is_active"]:
        if group_code:
            raise ServiceError(
                "group_code_invalid",
                "Группа не найдена: проверьте формат и номер группы",
            )
        raise ServiceError("stream_required", "Выберите группу")

    if course is not None and course_number(int(stream["entry_year"])) != int(course):
        raise ServiceError(
            "group_code_invalid",
            "Группа не найдена: проверьте формат и номер группы",
        )

    try:
        clean_name = validate_name(full_name)
    except ValueError as exc:
        raise ServiceError("name_invalid", "Укажите ФИО полностью") from exc

    elective_id = _single_choice(elective_ids)
    resolved_stream_id = int(stream["id"])
    campaign_id = int(campaign["id"])

    normalized = normalize_name(clean_name)
    existing = await repo.find_submission(
        db,
        campaign_id=campaign_id,
        stream_id=resolved_stream_id,
        normalized_name=normalized,
        moodle_user_id=moodle_user_id,
    )
    exclude_id = int(existing["id"]) if existing else None
    limit, scope = await _validate_choice(
        db,
        campaign_id=campaign_id,
        stream_id=resolved_stream_id,
        elective_id=elective_id,
        exclude_submission_id=exclude_id,
    )

    display_group = f"{stream['code']}-{group}" if group else stream["code"]
    submission_id, created = await repo.upsert_submission(
        db,
        campaign_id=campaign_id,
        stream_id=resolved_stream_id,
        full_name=clean_name,
        normalized_name=normalized,
        group_code=display_group,
        moodle_user_id=moodle_user_id,
        moodle_username=moodle_username,
    )
    placed = await repo.set_choice(
        db,
        submission_id=submission_id,
        elective_id=elective_id,
        campaign_id=campaign_id,
        limit=limit,
        stream_id=scope,
    )
    if not placed:
        if created:
            await repo.delete_submission(db, submission_id)
        raise ServiceError("elective_full", "На элективе закончились свободные места", status=409)

    payload = await repo.submission_payload(db, submission_id)
    if not payload:
        raise ServiceError("submission_failed", "Не удалось сохранить заявку", status=500)
    return serialize_submission(payload), created


async def update_priorities(
    db: aiosqlite.Connection, submission_id: int, elective_ids: list[int]
) -> dict:
    campaign = await _open_campaign(db)
    submission = await repo.get_submission(db, submission_id)
    if not submission or int(submission["campaign_id"]) != int(campaign["id"]):
        raise ServiceError("submission_not_found", "Заявка не найдена — войдите заново", status=404)

    elective_id = _single_choice(elective_ids)
    limit, scope = await _validate_choice(
        db,
        campaign_id=int(campaign["id"]),
        stream_id=int(submission["stream_id"]),
        elective_id=elective_id,
        exclude_submission_id=submission_id,
    )
    placed = await repo.set_choice(
        db,
        submission_id=submission_id,
        elective_id=elective_id,
        campaign_id=int(campaign["id"]),
        limit=limit,
        stream_id=scope,
    )
    if not placed:
        raise ServiceError("elective_full", "На элективе закончились свободные места", status=409)

    payload = await repo.submission_payload(db, submission_id)
    if not payload:
        raise ServiceError("submission_not_found", "Заявка не найдена", status=404)
    return serialize_submission(payload)


async def login(
    db: aiosqlite.Connection, *, full_name: str, group_code: str
) -> dict | None:
    """Ищет уже существующую заявку по ФИО и группе (вход в личный кабинет)."""
    from app.services import campaigns

    campaign = await campaigns.get_current(db)
    if not campaign:
        return None

    stream, _group = await _resolve_stream(db, stream_id=None, group_code=group_code)
    if not stream or not stream["is_active"]:
        raise ServiceError(
            "group_code_invalid",
            "Группа не найдена: проверьте формат и номер группы",
        )

    try:
        clean_name = validate_name(full_name)
    except ValueError as exc:
        raise ServiceError("name_invalid", "Укажите ФИО полностью") from exc

    existing = await repo.find_submission(
        db,
        campaign_id=int(campaign["id"]),
        stream_id=int(stream["id"]),
        normalized_name=normalize_name(clean_name),
    )
    if not existing:
        return None

    payload = await repo.submission_payload(db, int(existing["id"]))
    return serialize_submission(payload) if payload else None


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


async def promote_from_wishlist(
    db: aiosqlite.Connection, campaign_id: int, elective_id: int
) -> dict | None:
    """Автоматически зачисляет первого из листа ожидания (приоритет 1→2, далее FIFO)."""
    async with db.execute(
        """
        SELECT * FROM wishlist
        WHERE campaign_id = ? AND elective_id = ?
        ORDER BY priority ASC, created_at ASC, id ASC
        LIMIT 1
        """,
        (campaign_id, elective_id),
    ) as cur:
        row = await cur.fetchone()
    if not row:
        return None
    w = dict(row)
    existing = await repo.find_submission(
        db,
        campaign_id=campaign_id,
        stream_id=int(w["stream_id"]),
        normalized_name=w["normalized_name"],
    )
    if existing:
        sub_id = int(existing["id"])
        await db.execute("DELETE FROM priorities WHERE submission_id = ?", (sub_id,))
        await db.execute(
            "INSERT INTO priorities (submission_id, elective_id, priority) VALUES (?, ?, 1)",
            (sub_id, elective_id),
        )
    else:
        cur = await db.execute(
            """
            INSERT INTO submissions (
                campaign_id, stream_id, full_name, normalized_name, group_code
            )
            VALUES (?, ?, ?, ?, ?)
            """,
            (
                campaign_id,
                int(w["stream_id"]),
                w["full_name"],
                w["normalized_name"],
                w.get("group_code") or "",
            ),
        )
        sub_id = int(cur.lastrowid or 0)
        if sub_id:
            await db.execute(
                "INSERT INTO priorities (submission_id, elective_id, priority) VALUES (?, ?, 1)",
                (sub_id, elective_id),
            )
    await db.execute("DELETE FROM wishlist WHERE id = ?", (int(w["id"]),))
    await db.commit()
    return w


async def cancel_submission(db: aiosqlite.Connection, submission_id: int) -> bool:
    """Отменяет запись студента в открытой кампании и освобождает место."""
    campaign = await _open_campaign(db)
    submission = await repo.get_submission(db, submission_id)
    if not submission:
        raise ServiceError("submission_not_found", "Заявка не найдена", status=404)
    if int(submission["campaign_id"]) != int(campaign["id"]):
        raise ServiceError("campaign_closed", "Нельзя отменить заявку прошлой кампании", status=409)
    async with db.execute(
        "SELECT elective_id FROM priorities WHERE submission_id = ?", (submission_id,)
    ) as cur:
        freed_ids = [int(r["elective_id"]) for r in await cur.fetchall()]
    await db.execute("DELETE FROM submissions WHERE id = ?", (submission_id,))
    await db.commit()
    for eid in freed_ids:
        await promote_from_wishlist(db, int(campaign["id"]), eid)
    return True
