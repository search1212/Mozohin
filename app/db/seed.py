"""Стартовые данные: потоки, элективы кафедры и первая кампания выбора."""

from __future__ import annotations

import json
import logging
import time
from pathlib import Path

import aiosqlite

log = logging.getLogger(__name__)

SEED_FILE = Path(__file__).with_name("seed_electives.json")
SEED_VERSION = "1"
CAMPAIGN_DAYS = 14


def academic_year_start(ts: int | None = None) -> int:
    """Год начала учебного года (1 сентября): в ноябре 2026 → 2026."""
    stamp = time.localtime(ts or time.time())
    return stamp.tm_year if stamp.tm_mon >= 9 else stamp.tm_year - 1


def course_number(entry_year: int, ts: int | None = None) -> int:
    """Курс обучения для года поступления."""
    return max(1, academic_year_start(ts) - entry_year + 1)


async def _seed_streams(db: aiosqlite.Connection, data: dict) -> dict[str, int]:
    ids: dict[str, int] = {}
    for stream in data["streams"]:
        async with db.execute("SELECT id FROM streams WHERE code = ?", (stream["code"],)) as cur:
            row = await cur.fetchone()
        if row:
            ids[stream["code"]] = int(row["id"])
            continue
        cur = await db.execute(
            """
            INSERT INTO streams (code, entry_year, program, title, is_active)
            VALUES (?, ?, ?, ?, ?)
            """,
            (
                stream["code"],
                stream["entry_year"],
                stream["program"],
                stream["title"],
                int(stream.get("is_active", True)),
            ),
        )
        ids[stream["code"]] = int(cur.lastrowid or 0)
    await db.commit()
    return ids


async def _seed_electives(db: aiosqlite.Connection, data: dict, stream_ids: dict[str, int]) -> None:
    target_streams = [stream_ids[code] for code in data["seed_streams"] if code in stream_ids]
    for elective in data["electives"]:
        async with db.execute(
            "SELECT id FROM electives WHERE lower(title) = lower(?)", (elective["title"],)
        ) as cur:
            row = await cur.fetchone()
        if row:
            elective_id = int(row["id"])
        else:
            cur = await db.execute(
                """
                INSERT INTO electives (
                    title, short_description, description, teacher, teacher_bio,
                    image_url, capacity, min_capacity, is_active, notes, sort_order
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    elective["title"],
                    elective["short_description"],
                    elective["description"],
                    elective["teacher"],
                    elective["teacher_bio"],
                    elective.get("image_url", ""),
                    elective["capacity"],
                    elective["min_capacity"],
                    int(elective.get("is_active", True)),
                    elective.get("notes", ""),
                    elective.get("sort_order", 0),
                ),
            )
            elective_id = int(cur.lastrowid or 0)

        for stream_id in target_streams:
            await db.execute(
                """
                INSERT OR IGNORE INTO elective_streams (elective_id, stream_id, capacity)
                VALUES (?, ?, NULL)
                """,
                (elective_id, stream_id),
            )
    await db.commit()


async def _seed_campaign(db: aiosqlite.Connection) -> None:
    async with db.execute("SELECT COUNT(*) AS c FROM campaigns") as cur:
        row = await cur.fetchone()
    if row and int(row["c"]) > 0:
        return
    started = int(time.time())
    await db.execute(
        """
        INSERT INTO campaigns (title, opens_at, closes_at, status)
        VALUES (?, ?, ?, 'open')
        """,
        (
            f"Выбор элективов {academic_year_start()}/{academic_year_start() + 1}",
            started,
            started + CAMPAIGN_DAYS * 86400,
        ),
    )
    await db.commit()


async def seed_database(db: aiosqlite.Connection) -> None:
    """Стартовые данные применяются один раз, повторный запуск ничего не дублирует."""
    async with db.execute(
        "SELECT value FROM app_meta WHERE key = 'seed_version'"
    ) as cur:
        row = await cur.fetchone()
    if row and row["value"] == SEED_VERSION:
        return

    if not SEED_FILE.exists():
        log.warning("файл стартовых элективов не найден: %s", SEED_FILE)
        return
    data = json.loads(SEED_FILE.read_text(encoding="utf-8-sig"))
    stream_ids = await _seed_streams(db, data)
    await _seed_electives(db, data, stream_ids)
    await _seed_campaign(db)
    await db.execute(
        "INSERT OR REPLACE INTO app_meta (key, value) VALUES ('seed_version', ?)",
        (SEED_VERSION,),
    )
    await db.commit()
    log.info("стартовые данные применены: потоков %s", len(stream_ids))
