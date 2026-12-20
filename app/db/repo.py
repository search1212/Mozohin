"""Репозиторий: все SQL-запросы приложения живут здесь."""

from __future__ import annotations

import json
import logging
import time
from collections.abc import AsyncIterator, Sequence
from contextlib import asynccontextmanager
from typing import Any

import aiosqlite

log = logging.getLogger(__name__)


@asynccontextmanager
async def _transaction(db: aiosqlite.Connection) -> AsyncIterator[None]:
    """Явная транзакция записи (BEGIN IMMEDIATE): защищает квоты от гонок."""
    await db.commit()
    await db.execute("BEGIN IMMEDIATE")
    try:
        yield
    except BaseException:
        await db.rollback()
        raise
    await db.commit()


def now() -> int:
    """Текущее время в Unix-секундах."""
    return int(time.time())


def _rows(rows: Sequence[aiosqlite.Row]) -> list[dict[str, Any]]:
    return [dict(row) for row in rows]


# --------------------------------------------------------------------------- потоки


async def list_streams(db: aiosqlite.Connection, *, active_only: bool = False) -> list[dict]:
    sql = "SELECT * FROM streams"
    params: tuple[Any, ...] = ()
    if active_only:
        sql += " WHERE is_active = 1"
    sql += " ORDER BY entry_year DESC, code"
    async with db.execute(sql, params) as cur:
        return _rows(await cur.fetchall())


async def get_stream(db: aiosqlite.Connection, stream_id: int) -> dict | None:
    async with db.execute("SELECT * FROM streams WHERE id = ?", (stream_id,)) as cur:
        row = await cur.fetchone()
    return dict(row) if row else None


async def get_stream_by_code(db: aiosqlite.Connection, code: str) -> dict | None:
    async with db.execute("SELECT * FROM streams WHERE code = ?", (code,)) as cur:
        row = await cur.fetchone()
    return dict(row) if row else None


async def create_stream(
    db: aiosqlite.Connection,
    *,
    code: str,
    entry_year: int,
    program: str,
    title: str = "",
    is_active: bool = True,
) -> int:
    cur = await db.execute(
        """
        INSERT INTO streams (code, entry_year, program, title, is_active)
        VALUES (?, ?, ?, ?, ?)
        """,
        (code, entry_year, program, title, int(is_active)),
    )
    await db.commit()
    return int(cur.lastrowid or 0)


async def update_stream(db: aiosqlite.Connection, stream_id: int, fields: dict) -> None:
    allowed = {"code", "entry_year", "program", "title", "is_active"}
    data = {k: v for k, v in fields.items() if k in allowed}
    if not data:
        return
    assignments = ", ".join(f"{key} = ?" for key in data)
    await db.execute(
        f"UPDATE streams SET {assignments} WHERE id = ?",  # noqa: S608 — имена колонок из whitelist
        (*data.values(), stream_id),
    )
    await db.commit()


async def delete_stream(db: aiosqlite.Connection, stream_id: int) -> None:
    await db.execute("DELETE FROM streams WHERE id = ?", (stream_id,))
    await db.commit()


async def stream_submissions_count(db: aiosqlite.Connection, stream_id: int) -> int:
    async with db.execute(
        "SELECT COUNT(*) AS c FROM submissions WHERE stream_id = ?", (stream_id,)
    ) as cur:
        row = await cur.fetchone()
    return int(row["c"]) if row else 0


# --------------------------------------------------------------------------- элективы


async def _resolve_campaign_target(
    db: aiosqlite.Connection,
    campaign_id: int | None = None,
    campaign_status: str | None = None,
) -> tuple[int | None, str | None]:
    if campaign_id is not None and campaign_status is not None:
        return campaign_id, campaign_status
    if campaign_id is not None:
        async with db.execute(
            "SELECT id, status FROM campaigns WHERE id = ?", (campaign_id,)
        ) as cur:
            row = await cur.fetchone()
        return (int(row["id"]), str(row["status"])) if row else (None, None)
    async with db.execute(
        "SELECT id, status FROM campaigns ORDER BY (status = 'open') DESC, id DESC LIMIT 1"
    ) as cur:
        row = await cur.fetchone()
    return (int(row["id"]), str(row["status"])) if row else (None, None)


async def list_electives(
    db: aiosqlite.Connection,
    *,
    active_only: bool = False,
    campaign_id: int | None = None,
    campaign_status: str | None = None,
) -> list[dict]:
    sql = "SELECT * FROM electives"
    if active_only:
        sql += " WHERE is_active = 1"
    sql += " ORDER BY sort_order, id"
    async with db.execute(sql) as cur:
        electives = _rows(await cur.fetchall())

    async with db.execute(
        """
        SELECT es.elective_id, es.stream_id, es.capacity, s.code, s.title
        FROM elective_streams es
        JOIN streams s ON s.id = es.stream_id
        """
    ) as cur:
        links = _rows(await cur.fetchall())

    target_id, target_status = await _resolve_campaign_target(db, campaign_id, campaign_status)
    enrolled: dict[int, int] = {}
    if target_id is not None:
        if target_status == "closed":
            async with db.execute(
                """
                SELECT elective_id, COUNT(*) AS enrolled
                FROM assignments
                WHERE campaign_id = ? AND status = 'assigned'
                GROUP BY elective_id
                """,
                (target_id,),
            ) as cur:
                enrolled = {
                    int(row["elective_id"]): int(row["enrolled"])
                    for row in await cur.fetchall()
                    if row["elective_id"] is not None
                }
        else:
            enrolled = await choice_counts(db, target_id)

    by_elective: dict[int, list[dict]] = {}
    for link in links:
        by_elective.setdefault(link["elective_id"], []).append(link)

    for elective in electives:
        elective["streams"] = by_elective.get(elective["id"], [])
        elective["enrolled"] = int(enrolled.get(elective["id"], 0))
    return electives


async def get_elective(db: aiosqlite.Connection, elective_id: int) -> dict | None:
    async with db.execute("SELECT * FROM electives WHERE id = ?", (elective_id,)) as cur:
        row = await cur.fetchone()
    if not row:
        return None
    elective = dict(row)
    async with db.execute(
        """
        SELECT es.stream_id, es.capacity, s.code, s.title
        FROM elective_streams es
        JOIN streams s ON s.id = es.stream_id
        WHERE es.elective_id = ?
        """,
        (elective_id,),
    ) as cur:
        elective["streams"] = _rows(await cur.fetchall())
    return elective


ELECTIVE_FIELDS = (
    "title",
    "short_description",
    "description",
    "teacher",
    "teacher_bio",
    "image_url",
    "capacity",
    "min_capacity",
    "is_active",
    "notes",
    "sort_order",
)


async def create_elective(db: aiosqlite.Connection, fields: dict) -> int:
    data = {key: fields[key] for key in ELECTIVE_FIELDS if key in fields}
    columns = ", ".join(data)
    placeholders = ", ".join("?" for _ in data)
    cur = await db.execute(
        f"INSERT INTO electives ({columns}) VALUES ({placeholders})",  # noqa: S608
        tuple(data.values()),
    )
    await db.commit()
    return int(cur.lastrowid or 0)


async def update_elective(db: aiosqlite.Connection, elective_id: int, fields: dict) -> None:
    data = {k: v for k, v in fields.items() if k in ELECTIVE_FIELDS}
    if not data:
        return
    assignments = ", ".join(f"{key} = ?" for key in data)
    await db.execute(
        f"UPDATE electives SET {assignments} WHERE id = ?",  # noqa: S608
        (*data.values(), elective_id),
    )
    await db.commit()


async def delete_elective(db: aiosqlite.Connection, elective_id: int) -> None:
    await db.execute("DELETE FROM electives WHERE id = ?", (elective_id,))
    await db.commit()


async def elective_assignments_count(db: aiosqlite.Connection, elective_id: int) -> int:
    async with db.execute(
        "SELECT COUNT(*) AS c FROM assignments WHERE elective_id = ?", (elective_id,)
    ) as cur:
        row = await cur.fetchone()
    return int(row["c"]) if row else 0


async def elective_choices_count(db: aiosqlite.Connection, elective_id: int) -> int:
    async with db.execute(
        "SELECT COUNT(*) AS c FROM priorities WHERE elective_id = ?", (elective_id,)
    ) as cur:
        row = await cur.fetchone()
    return int(row["c"]) if row else 0


async def set_elective_streams(
    db: aiosqlite.Connection, elective_id: int, links: list[dict]
) -> None:
    """Полностью заменяет привязки электива к потокам."""
    async with _transaction(db):
        await db.execute("DELETE FROM elective_streams WHERE elective_id = ?", (elective_id,))
        await db.executemany(
            "INSERT INTO elective_streams (elective_id, stream_id, capacity) VALUES (?, ?, ?)",
            [(elective_id, int(link["stream_id"]), link.get("capacity")) for link in links],
        )


async def electives_for_stream(
    db: aiosqlite.Connection,
    stream_id: int,
    *,
    active_only: bool = True,
    campaign_id: int | None = None,
    campaign_status: str | None = None,
) -> list[dict]:
    """Элективы, доступные потоку, с эффективной вместимостью и занятостью в рамках кампании."""
    sql = """
        SELECT e.*, es.capacity AS stream_capacity
        FROM elective_streams es
        JOIN electives e ON e.id = es.elective_id
        WHERE es.stream_id = ?
    """
    if active_only:
        sql += " AND e.is_active = 1"
    sql += " ORDER BY e.sort_order, e.id"
    async with db.execute(sql, (stream_id,)) as cur:
        electives = _rows(await cur.fetchall())

    target_id, target_status = await _resolve_campaign_target(db, campaign_id, campaign_status)

    for elective in electives:
        scope = elective["stream_capacity"] is not None
        limit = elective["stream_capacity"] if scope else elective["capacity"]
        count = 0
        if target_id is not None:
            if target_status == "closed":
                count = await enrolled_for(
                    db,
                    target_id,
                    int(elective["id"]),
                    stream_id=stream_id if scope else None,
                )
            else:
                count = await choice_count(
                    db,
                    target_id,
                    int(elective["id"]),
                    stream_id=stream_id if scope else None,
                )
        elective["enrolled"] = count
        elective["limit"] = int(limit)
        elective["stream_scoped"] = scope
    return electives


async def capacity_info(
    db: aiosqlite.Connection, elective_id: int, stream_id: int
) -> tuple[int, bool] | None:
    """Возвращает (лимит, ограничен_ли_потоком) или None, если электив недоступен."""
    async with db.execute(
        """
        SELECT e.capacity AS elective_capacity, es.capacity AS stream_capacity
        FROM electives e
        JOIN elective_streams es ON es.elective_id = e.id AND es.stream_id = ?
        WHERE e.id = ?
        """,
        (stream_id, elective_id),
    ) as cur:
        row = await cur.fetchone()
    if not row or row["stream_capacity"] is None and row["elective_capacity"] is None:
        return None
    if row["stream_capacity"] is not None:
        return int(row["stream_capacity"]), True
    return int(row["elective_capacity"]), False


async def enrolled_for(
    db: aiosqlite.Connection,
    campaign_id: int,
    elective_id: int,
    *,
    stream_id: int | None = None,
) -> int:
    """Сколько мест занято: при stream_id — внутри потока, иначе по всем."""
    sql = """
        SELECT COUNT(*) AS c
        FROM assignments a
        JOIN submissions s ON s.id = a.submission_id
        WHERE a.campaign_id = ? AND a.elective_id = ? AND a.status = 'assigned'
    """
    params: list[Any] = [campaign_id, elective_id]
    if stream_id is not None:
        sql += " AND s.stream_id = ?"
        params.append(stream_id)
    async with db.execute(sql, tuple(params)) as cur:
        row = await cur.fetchone()
    return int(row["c"]) if row else 0


# --------------------------------------------------------------------------- кампании


async def list_campaigns(db: aiosqlite.Connection) -> list[dict]:
    async with db.execute(
        """
        SELECT c.*,
               (SELECT COUNT(*) FROM submissions s WHERE s.campaign_id = c.id) AS submissions
        FROM campaigns c
        ORDER BY c.id DESC
        """
    ) as cur:
        return _rows(await cur.fetchall())


async def get_campaign(db: aiosqlite.Connection, campaign_id: int) -> dict | None:
    async with db.execute("SELECT * FROM campaigns WHERE id = ?", (campaign_id,)) as cur:
        row = await cur.fetchone()
    return dict(row) if row else None


async def latest_campaign(db: aiosqlite.Connection) -> dict | None:
    async with db.execute("SELECT * FROM campaigns ORDER BY id DESC LIMIT 1") as cur:
        row = await cur.fetchone()
    return dict(row) if row else None


async def create_campaign(
    db: aiosqlite.Connection, *, title: str, opens_at: int, closes_at: int, status: str = "draft"
) -> int:
    cur = await db.execute(
        "INSERT INTO campaigns (title, opens_at, closes_at, status) VALUES (?, ?, ?, ?)",
        (title, opens_at, closes_at, status),
    )
    await db.commit()
    return int(cur.lastrowid or 0)


async def update_campaign_status(
    db: aiosqlite.Connection, campaign_id: int, status: str, closed_at: int | None = None
) -> None:
    await db.execute(
        "UPDATE campaigns SET status = ?, closed_at = ? WHERE id = ?",
        (status, closed_at, campaign_id),
    )
    await db.commit()


async def close_campaign_atomic(
    db: aiosqlite.Connection, campaign_id: int, closed_at: int
) -> bool:
    """Атомарно переводит открытую кампанию в закрытую (защита от повторного закрытия)."""
    cur = await db.execute(
        "UPDATE campaigns SET status = 'closed', closed_at = ? WHERE id = ? AND status = 'open'",
        (closed_at, campaign_id),
    )
    await db.commit()
    return (cur.rowcount or 0) > 0


async def update_campaign(
    db: aiosqlite.Connection, campaign_id: int, *, title: str, opens_at: int, closes_at: int
) -> None:
    await db.execute(
        "UPDATE campaigns SET title = ?, opens_at = ?, closes_at = ? WHERE id = ?",
        (title, opens_at, closes_at, campaign_id),
    )
    await db.commit()


async def delete_campaign(db: aiosqlite.Connection, campaign_id: int) -> None:
    await db.execute("DELETE FROM campaigns WHERE id = ?", (campaign_id,))
    await db.commit()


async def campaign_submissions_count(db: aiosqlite.Connection, campaign_id: int) -> int:
    async with db.execute(
        "SELECT COUNT(*) AS c FROM submissions WHERE campaign_id = ?", (campaign_id,)
    ) as cur:
        row = await cur.fetchone()
    return int(row["c"]) if row else 0


# --------------------------------------------------------------------------- заявки


async def find_submission(
    db: aiosqlite.Connection,
    *,
    campaign_id: int,
    stream_id: int,
    normalized_name: str,
    moodle_user_id: int | None = None,
) -> dict | None:
    """Ищет заявку студента по Moodle ID или по (кампания, поток, нормализованное ФИО)."""
    if moodle_user_id is not None:
        async with db.execute(
            """
            SELECT id FROM submissions
            WHERE campaign_id = ? AND moodle_user_id = ?
            """,
            (campaign_id, moodle_user_id),
        ) as cur:
            row = await cur.fetchone()
        if row:
            return dict(row)
    async with db.execute(
        """
        SELECT id FROM submissions
        WHERE campaign_id = ? AND stream_id = ? AND normalized_name = ?
        """,
        (campaign_id, stream_id, normalized_name),
    ) as cur:
        row = await cur.fetchone()
    return dict(row) if row else None


async def upsert_submission(
    db: aiosqlite.Connection,
    *,
    campaign_id: int,
    stream_id: int,
    full_name: str,
    normalized_name: str,
    group_code: str = "",
    moodle_user_id: int | None = None,
    moodle_username: str = "",
) -> tuple[int, bool]:
    """Создаёт или обновляет заявку. Возвращает (id, создана_ли)."""
    row = await find_submission(
        db,
        campaign_id=campaign_id,
        stream_id=stream_id,
        normalized_name=normalized_name,
        moodle_user_id=moodle_user_id,
    )
    if row:
        submission_id = int(row["id"])
        await db.execute(
            """
            UPDATE submissions
            SET stream_id = ?,
                full_name = ?,
                normalized_name = ?,
                group_code = ?,
                moodle_user_id = COALESCE(?, moodle_user_id),
                moodle_username = CASE WHEN ? <> '' THEN ? ELSE moodle_username END,
                updated_at = ?
            WHERE id = ?
            """,
            (
                stream_id,
                full_name,
                normalized_name,
                group_code,
                moodle_user_id,
                moodle_username,
                moodle_username,
                now(),
                submission_id,
            ),
        )
        await db.commit()
        return submission_id, False

    cur = await db.execute(
        """
        INSERT INTO submissions (
            campaign_id, stream_id, full_name, normalized_name, group_code,
            moodle_user_id, moodle_username
        )
        VALUES (?, ?, ?, ?, ?, ?, ?)
        """,
        (
            campaign_id,
            stream_id,
            full_name,
            normalized_name,
            group_code,
            moodle_user_id,
            moodle_username,
        ),
    )
    await db.commit()
    return int(cur.lastrowid or 0), True


async def delete_submission(db: aiosqlite.Connection, submission_id: int) -> None:
    await db.execute("DELETE FROM submissions WHERE id = ?", (submission_id,))
    await db.commit()


async def get_submission(db: aiosqlite.Connection, submission_id: int) -> dict | None:
    async with db.execute(
        """
        SELECT s.*, st.code AS stream_code, st.title AS stream_title,
               st.entry_year AS stream_entry_year
        FROM submissions s
        JOIN streams st ON st.id = s.stream_id
        WHERE s.id = ?
        """,
        (submission_id,),
    ) as cur:
        row = await cur.fetchone()
    return dict(row) if row else None


async def list_submissions(db: aiosqlite.Connection, campaign_id: int) -> list[dict]:
    async with db.execute(
        """
        SELECT s.*, st.code AS stream_code, st.title AS stream_title,
               st.entry_year AS stream_entry_year
        FROM submissions s
        JOIN streams st ON st.id = s.stream_id
        WHERE s.campaign_id = ?
        ORDER BY s.created_at, s.id
        """,
        (campaign_id,),
    ) as cur:
        return _rows(await cur.fetchall())


async def set_priorities(
    db: aiosqlite.Connection, submission_id: int, elective_ids: Sequence[int]
) -> None:
    async with _transaction(db):
        await db.execute("DELETE FROM priorities WHERE submission_id = ?", (submission_id,))
        await db.executemany(
            "INSERT INTO priorities (submission_id, elective_id, priority) VALUES (?, ?, ?)",
            [
                (submission_id, elective_id, index + 1)
                for index, elective_id in enumerate(elective_ids)
            ],
        )
        await db.execute(
            "UPDATE submissions SET updated_at = ? WHERE id = ?", (now(), submission_id)
        )


async def get_priorities(db: aiosqlite.Connection, submission_id: int) -> list[dict]:
    async with db.execute(
        """
        SELECT p.priority, p.elective_id, e.title
        FROM priorities p
        JOIN electives e ON e.id = p.elective_id
        WHERE p.submission_id = ?
        ORDER BY p.priority
        """,
        (submission_id,),
    ) as cur:
        return _rows(await cur.fetchall())


async def choice_count(
    db: aiosqlite.Connection,
    campaign_id: int,
    elective_id: int,
    *,
    stream_id: int | None = None,
    exclude_submission_id: int | None = None,
) -> int:
    """Сколько студентов уже выбрали электив (живые выборы, не распределение)."""
    sql = """
        SELECT COUNT(*) AS c
        FROM priorities p
        JOIN submissions s ON s.id = p.submission_id
        WHERE s.campaign_id = ? AND p.elective_id = ? AND p.priority = 1
    """
    params: list[Any] = [campaign_id, elective_id]
    if stream_id is not None:
        sql += " AND s.stream_id = ?"
        params.append(stream_id)
    if exclude_submission_id is not None:
        sql += " AND p.submission_id <> ?"
        params.append(exclude_submission_id)
    async with db.execute(sql, tuple(params)) as cur:
        row = await cur.fetchone()
    return int(row["c"]) if row else 0


async def choice_counts(
    db: aiosqlite.Connection, campaign_id: int, *, stream_id: int | None = None
) -> dict[int, int]:
    """Живые выборы кампании: ключ — id электива, значение — число студентов."""
    sql = """
        SELECT p.elective_id, COUNT(*) AS c
        FROM priorities p
        JOIN submissions s ON s.id = p.submission_id
        WHERE s.campaign_id = ? AND p.priority = 1
    """
    params: list[Any] = [campaign_id]
    if stream_id is not None:
        sql += " AND s.stream_id = ?"
        params.append(stream_id)
    sql += " GROUP BY p.elective_id"
    async with db.execute(sql, tuple(params)) as cur:
        return {int(row["elective_id"]): int(row["c"]) for row in await cur.fetchall()}


async def set_choice(
    db: aiosqlite.Connection,
    *,
    submission_id: int,
    elective_id: int,
    campaign_id: int,
    limit: int,
    stream_id: int | None = None,
) -> bool:
    """Атомарно ставит единственный выбор, если на элективе осталось место."""
    async with _transaction(db):
        used = await choice_count(
            db,
            campaign_id,
            elective_id,
            stream_id=stream_id,
            exclude_submission_id=submission_id,
        )
        if used >= limit:
            return False
        await db.execute("DELETE FROM priorities WHERE submission_id = ?", (submission_id,))
        await db.execute(
            """
            INSERT INTO priorities (submission_id, elective_id, priority)
            VALUES (?, ?, 1)
            """,
            (submission_id, elective_id),
        )
        await db.execute(
            "UPDATE submissions SET updated_at = ? WHERE id = ?", (now(), submission_id)
        )
    return True


async def campaign_priorities(db: aiosqlite.Connection, campaign_id: int) -> list[dict]:
    """Все приоритеты кампании одним запросом — для распределения и статистики."""
    async with db.execute(
        """
        SELECT p.submission_id, p.priority, p.elective_id, e.title
        FROM priorities p
        JOIN submissions s ON s.id = p.submission_id
        JOIN electives e ON e.id = p.elective_id
        WHERE s.campaign_id = ?
        ORDER BY p.submission_id, p.priority
        """,
        (campaign_id,),
    ) as cur:
        return _rows(await cur.fetchall())


async def submission_payload(db: aiosqlite.Connection, submission_id: int) -> dict | None:
    submission = await get_submission(db, submission_id)
    if not submission:
        return None
    submission["priorities"] = await get_priorities(db, submission_id)
    return submission


# --------------------------------------------------------------------------- результаты


async def clear_assignments(
    db: aiosqlite.Connection, campaign_id: int, *, keep_manual: bool = True
) -> None:
    if keep_manual:
        await db.execute(
            "DELETE FROM assignments WHERE campaign_id = ? AND is_manual = 0", (campaign_id,)
        )
    else:
        await db.execute("DELETE FROM assignments WHERE campaign_id = ?", (campaign_id,))
    await db.commit()


async def list_assignments(db: aiosqlite.Connection, campaign_id: int) -> list[dict]:
    async with db.execute(
        """
        SELECT a.*, s.full_name, s.group_code, s.moodle_username, s.stream_id,
               st.code AS stream_code, e.title AS elective_title
        FROM assignments a
        JOIN submissions s ON s.id = a.submission_id
        JOIN streams st ON st.id = s.stream_id
        LEFT JOIN electives e ON e.id = a.elective_id
        WHERE a.campaign_id = ?
        ORDER BY a.id
        """,
        (campaign_id,),
    ) as cur:
        return _rows(await cur.fetchall())


async def get_assignment(db: aiosqlite.Connection, submission_id: int) -> dict | None:
    async with db.execute(
        "SELECT * FROM assignments WHERE submission_id = ?", (submission_id,)
    ) as cur:
        row = await cur.fetchone()
    return dict(row) if row else None


async def upsert_assignment(
    db: aiosqlite.Connection,
    *,
    campaign_id: int,
    submission_id: int,
    elective_id: int | None,
    priority: int | None,
    status: str = "assigned",
    is_manual: bool = False,
) -> None:
    await db.execute(
        """
        INSERT INTO assignments
            (campaign_id, submission_id, elective_id, priority, status, is_manual)
        VALUES (?, ?, ?, ?, ?, ?)
        ON CONFLICT (submission_id) DO UPDATE SET
            campaign_id = excluded.campaign_id,
            elective_id = excluded.elective_id,
            priority    = excluded.priority,
            status      = excluded.status,
            is_manual   = excluded.is_manual
        """,
        (campaign_id, submission_id, elective_id, priority, status, int(is_manual)),
    )
    await db.commit()


async def delete_assignment(db: aiosqlite.Connection, submission_id: int) -> None:
    await db.execute("DELETE FROM assignments WHERE submission_id = ?", (submission_id,))
    await db.commit()


async def manual_assignment_counts(
    db: aiosqlite.Connection, campaign_id: int
) -> dict[tuple[int, int], int]:
    """Занятые ручные места: ключ (elective_id, stream_id)."""
    async with db.execute(
        """
        SELECT a.elective_id, s.stream_id, COUNT(*) AS c
        FROM assignments a
        JOIN submissions s ON s.id = a.submission_id
        WHERE a.campaign_id = ? AND a.is_manual = 1 AND a.status = 'assigned'
        GROUP BY a.elective_id, s.stream_id
        """,
        (campaign_id,),
    ) as cur:
        rows = _rows(await cur.fetchall())
    return {(int(row["elective_id"]), int(row["stream_id"])): int(row["c"]) for row in rows}


# --------------------------------------------------------------------------- журналы


async def save_distribution_run(db: aiosqlite.Connection, campaign_id: int, summary: dict) -> int:
    cur = await db.execute(
        "INSERT INTO distribution_runs (campaign_id, summary) VALUES (?, ?)",
        (campaign_id, json.dumps(summary, ensure_ascii=False)),
    )
    await db.commit()
    return int(cur.lastrowid or 0)


async def latest_distribution_run(db: aiosqlite.Connection, campaign_id: int) -> dict | None:
    async with db.execute(
        "SELECT * FROM distribution_runs WHERE campaign_id = ? ORDER BY id DESC LIMIT 1",
        (campaign_id,),
    ) as cur:
        row = await cur.fetchone()
    if not row:
        return None
    data = dict(row)
    data["summary"] = json.loads(data["summary"])
    return data


async def save_import_batch(
    db: aiosqlite.Connection, *, source_text: str, model: str, raw_response: str
) -> int:
    cur = await db.execute(
        """
        INSERT INTO import_batches (source_text, model, raw_response)
        VALUES (?, ?, ?)
        """,
        (source_text, model, raw_response),
    )
    await db.commit()
    return int(cur.lastrowid or 0)


async def get_import_batch(db: aiosqlite.Connection, batch_id: int) -> dict | None:
    async with db.execute("SELECT * FROM import_batches WHERE id = ?", (batch_id,)) as cur:
        row = await cur.fetchone()
    return dict(row) if row else None


async def add_wishlist_item(
    db: aiosqlite.Connection,
    *,
    campaign_id: int,
    stream_id: int,
    full_name: str,
    normalized_name: str,
    group_code: str,
    elective_id: int,
    priority: int = 1,
) -> dict:
    prio = 1 if int(priority) <= 1 else 2
    await db.execute(
        """
        INSERT INTO wishlist (
            campaign_id, stream_id, full_name, normalized_name, group_code, elective_id, priority
        )
        VALUES (?, ?, ?, ?, ?, ?, ?)
        ON CONFLICT(campaign_id, stream_id, normalized_name, elective_id)
        DO UPDATE SET
            full_name = excluded.full_name,
            group_code = excluded.group_code,
            priority = excluded.priority
        """,
        (campaign_id, stream_id, full_name, normalized_name, group_code, elective_id, prio),
    )
    await db.commit()
    async with db.execute(
        """
        SELECT * FROM wishlist
        WHERE campaign_id = ? AND stream_id = ? AND normalized_name = ? AND elective_id = ?
        """,
        (campaign_id, stream_id, normalized_name, elective_id),
    ) as cur:
        row = await cur.fetchone()
    return dict(row)


async def remove_wishlist_item(
    db: aiosqlite.Connection,
    *,
    campaign_id: int,
    stream_id: int,
    normalized_name: str,
    elective_id: int,
) -> bool:
    cur = await db.execute(
        """
        DELETE FROM wishlist
        WHERE campaign_id = ? AND stream_id = ? AND normalized_name = ? AND elective_id = ?
        """,
        (campaign_id, stream_id, normalized_name, elective_id),
    )
    await db.commit()
    return cur.rowcount > 0


async def list_wishlist_for_student(
    db: aiosqlite.Connection,
    *,
    campaign_id: int,
    stream_id: int,
    normalized_name: str,
) -> list[dict]:
    async with db.execute(
        """
        SELECT w.*, e.title AS elective_title
        FROM wishlist w
        JOIN electives e ON e.id = w.elective_id
        WHERE w.campaign_id = ? AND w.stream_id = ? AND w.normalized_name = ?
        ORDER BY w.created_at, w.id
        """,
        (campaign_id, stream_id, normalized_name),
    ) as cur:
        return [dict(r) for r in await cur.fetchall()]


async def wishlist_counts(db: aiosqlite.Connection, campaign_id: int) -> dict[int, int]:
    async with db.execute(
        """
        SELECT elective_id, COUNT(*) AS cnt
        FROM wishlist
        WHERE campaign_id = ?
        GROUP BY elective_id
        """,
        (campaign_id,),
    ) as cur:
        return {int(r["elective_id"]): int(r["cnt"]) for r in await cur.fetchall()}


async def list_wishlist_by_campaign(
    db: aiosqlite.Connection, campaign_id: int
) -> list[dict]:
    async with db.execute(
        """
        SELECT w.*, s.code AS stream_code, e.title AS elective_title
        FROM wishlist w
        JOIN streams s ON s.id = w.stream_id
        JOIN electives e ON e.id = w.elective_id
        WHERE w.campaign_id = ?
        ORDER BY w.created_at, w.id
        """,
        (campaign_id,),
    ) as cur:
        return [dict(r) for r in await cur.fetchall()]


async def upsert_roster_entries(
    db: aiosqlite.Connection, entries: list[dict]
) -> int:
    """Добавляет или обновляет студентов эталонного списка (с дедупликацией)."""
    count = 0
    for item in entries:
        await db.execute(
            """
            INSERT INTO roster (
                stream_id, group_code, full_name, normalized_name, moodle_username, source
            )
            VALUES (?, ?, ?, ?, ?, ?)
            ON CONFLICT(group_code, normalized_name)
            DO UPDATE SET
                stream_id = COALESCE(excluded.stream_id, roster.stream_id),
                full_name = excluded.full_name,
                moodle_username = CASE
                    WHEN excluded.moodle_username != '' THEN excluded.moodle_username
                    ELSE roster.moodle_username
                END,
                source = excluded.source
            """,
            (
                item.get("stream_id"),
                item.get("group_code") or "",
                item["full_name"],
                item["normalized_name"],
                item.get("moodle_username") or "",
                item.get("source") or "excel",
            ),
        )
        count += 1
    await db.commit()
    return count


async def list_roster(db: aiosqlite.Connection) -> list[dict]:
    async with db.execute(
        """
        SELECT r.*, s.code AS stream_code
        FROM roster r
        LEFT JOIN streams s ON s.id = r.stream_id
        ORDER BY r.group_code, r.full_name
        """
    ) as cur:
        return [dict(r) for r in await cur.fetchall()]
