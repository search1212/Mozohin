"""Подключение к SQLite, схема и инициализация базы."""

from __future__ import annotations

import logging
from pathlib import Path

import aiosqlite

log = logging.getLogger(__name__)

PRAGMA = """
PRAGMA journal_mode=WAL;
PRAGMA foreign_keys=ON;
PRAGMA busy_timeout=5000;
"""

SCHEMA = """
CREATE TABLE IF NOT EXISTS streams (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    code        TEXT    NOT NULL UNIQUE,
    entry_year  INTEGER NOT NULL,
    program     TEXT    NOT NULL,
    title       TEXT    NOT NULL DEFAULT '',
    is_active   INTEGER NOT NULL DEFAULT 1,
    created_at  INTEGER NOT NULL DEFAULT (strftime('%s','now'))
);

CREATE TABLE IF NOT EXISTS electives (
    id                INTEGER PRIMARY KEY AUTOINCREMENT,
    title             TEXT    NOT NULL,
    short_description TEXT    NOT NULL DEFAULT '',
    description       TEXT    NOT NULL DEFAULT '',
    teacher           TEXT    NOT NULL DEFAULT '',
    teacher_bio       TEXT    NOT NULL DEFAULT '',
    image_url         TEXT    NOT NULL DEFAULT '',
    capacity          INTEGER NOT NULL DEFAULT 20,
    min_capacity      INTEGER NOT NULL DEFAULT 0,
    is_active         INTEGER NOT NULL DEFAULT 1,
    notes             TEXT    NOT NULL DEFAULT '',
    sort_order        INTEGER NOT NULL DEFAULT 0,
    created_at        INTEGER NOT NULL DEFAULT (strftime('%s','now'))
);

CREATE TABLE IF NOT EXISTS elective_streams (
    elective_id INTEGER NOT NULL REFERENCES electives(id) ON DELETE CASCADE,
    stream_id   INTEGER NOT NULL REFERENCES streams(id)   ON DELETE CASCADE,
    capacity    INTEGER,
    PRIMARY KEY (elective_id, stream_id)
);

CREATE TABLE IF NOT EXISTS campaigns (
    id         INTEGER PRIMARY KEY AUTOINCREMENT,
    title      TEXT    NOT NULL,
    opens_at   INTEGER NOT NULL,
    closes_at  INTEGER NOT NULL,
    status     TEXT    NOT NULL DEFAULT 'draft',
    created_at INTEGER NOT NULL DEFAULT (strftime('%s','now')),
    closed_at  INTEGER,
    CHECK (status IN ('draft', 'open', 'closed'))
);

CREATE TABLE IF NOT EXISTS submissions (
    id              INTEGER PRIMARY KEY AUTOINCREMENT,
    campaign_id     INTEGER NOT NULL REFERENCES campaigns(id) ON DELETE CASCADE,
    stream_id       INTEGER NOT NULL REFERENCES streams(id),
    full_name       TEXT    NOT NULL,
    normalized_name TEXT    NOT NULL,
    group_code      TEXT    NOT NULL DEFAULT '',
    moodle_user_id  INTEGER,
    moodle_username TEXT    NOT NULL DEFAULT '',
    created_at      INTEGER NOT NULL DEFAULT (strftime('%s','now')),
    updated_at      INTEGER NOT NULL DEFAULT (strftime('%s','now')),
    UNIQUE (campaign_id, stream_id, normalized_name)
);

CREATE TABLE IF NOT EXISTS priorities (
    id            INTEGER PRIMARY KEY AUTOINCREMENT,
    submission_id INTEGER NOT NULL REFERENCES submissions(id) ON DELETE CASCADE,
    elective_id   INTEGER NOT NULL REFERENCES electives(id)    ON DELETE CASCADE,
    priority      INTEGER NOT NULL CHECK (priority BETWEEN 1 AND 3),
    UNIQUE (submission_id, priority),
    UNIQUE (submission_id, elective_id)
);

CREATE TABLE IF NOT EXISTS assignments (
    id            INTEGER PRIMARY KEY AUTOINCREMENT,
    campaign_id   INTEGER NOT NULL REFERENCES campaigns(id)   ON DELETE CASCADE,
    submission_id INTEGER NOT NULL UNIQUE REFERENCES submissions(id) ON DELETE CASCADE,
    elective_id   INTEGER REFERENCES electives(id) ON DELETE SET NULL,
    priority      INTEGER,
    status        TEXT    NOT NULL DEFAULT 'assigned',
    is_manual     INTEGER NOT NULL DEFAULT 0,
    created_at    INTEGER NOT NULL DEFAULT (strftime('%s','now')),
    CHECK (status IN ('assigned', 'waitlist'))
);

CREATE TABLE IF NOT EXISTS distribution_runs (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    campaign_id INTEGER NOT NULL REFERENCES campaigns(id) ON DELETE CASCADE,
    created_at  INTEGER NOT NULL DEFAULT (strftime('%s','now')),
    summary     TEXT    NOT NULL
);

CREATE TABLE IF NOT EXISTS import_batches (
    id           INTEGER PRIMARY KEY AUTOINCREMENT,
    source_text  TEXT    NOT NULL,
    model        TEXT    NOT NULL DEFAULT '',
    raw_response TEXT    NOT NULL DEFAULT '',
    created_at   INTEGER NOT NULL DEFAULT (strftime('%s','now'))
);

CREATE TABLE IF NOT EXISTS app_meta (
    key   TEXT PRIMARY KEY,
    value TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS wishlist (
    id              INTEGER PRIMARY KEY AUTOINCREMENT,
    campaign_id     INTEGER NOT NULL REFERENCES campaigns(id) ON DELETE CASCADE,
    stream_id       INTEGER NOT NULL REFERENCES streams(id) ON DELETE CASCADE,
    full_name       TEXT    NOT NULL,
    normalized_name TEXT    NOT NULL,
    group_code      TEXT    NOT NULL DEFAULT '',
    elective_id     INTEGER NOT NULL REFERENCES electives(id) ON DELETE CASCADE,
    priority        INTEGER NOT NULL DEFAULT 1,
    created_at      INTEGER NOT NULL DEFAULT (strftime('%s','now')),
    UNIQUE (campaign_id, stream_id, normalized_name, elective_id)
);

CREATE INDEX IF NOT EXISTS idx_wishlist_campaign_elective
    ON wishlist (campaign_id, elective_id);

CREATE TABLE IF NOT EXISTS roster (
    id              INTEGER PRIMARY KEY AUTOINCREMENT,
    stream_id       INTEGER REFERENCES streams(id) ON DELETE SET NULL,
    group_code      TEXT    NOT NULL DEFAULT '',
    full_name       TEXT    NOT NULL,
    normalized_name TEXT    NOT NULL,
    moodle_username TEXT    NOT NULL DEFAULT '',
    source          TEXT    NOT NULL DEFAULT 'excel',
    created_at      INTEGER NOT NULL DEFAULT (strftime('%s','now')),
    UNIQUE (group_code, normalized_name)
);

CREATE INDEX IF NOT EXISTS idx_submissions_campaign
    ON submissions (campaign_id, stream_id);
CREATE INDEX IF NOT EXISTS idx_priorities_elective
    ON priorities (elective_id);
CREATE INDEX IF NOT EXISTS idx_assignments_campaign
    ON assignments (campaign_id, elective_id);
"""

DEFAULT_COVERS: tuple[tuple[str, str], ...] = (
    ("предпринимательство", "/static/img/electives/entrepreneurship.svg"),
    ("python", "/static/img/electives/python-ai.svg"),
    ("социальные медиа", "/static/img/electives/social-media.svg"),
    ("цифровой рисунок", "/static/img/electives/digital-art.svg"),
    ("360", "/static/img/electives/vr-360.svg"),
    ("вайбкодинг", "/static/img/electives/vibecoding.svg"),
    ("объектно-ориентированное", "/static/img/electives/oop.svg"),
)


def default_cover_for(title: str) -> str:
    lowered = (title or "").lower()
    for keyword, url in DEFAULT_COVERS:
        if keyword in lowered:
            return url
    return ""


async def connect(path: Path | str) -> aiosqlite.Connection:
    """Открывает соединение с нужными прагмами."""
    db = await aiosqlite.connect(path)
    db.row_factory = aiosqlite.Row
    await db.executescript(PRAGMA)
    return db


async def _migrate(db: aiosqlite.Connection) -> None:
    """Догоняет схему существующей базы: добавляет недостающие колонки и обложки."""
    async with db.execute("PRAGMA table_info(wishlist)") as cur:
        wish_columns = {row["name"] for row in await cur.fetchall()}
    if wish_columns and "priority" not in wish_columns:
        await db.execute(
            "ALTER TABLE wishlist ADD COLUMN priority INTEGER NOT NULL DEFAULT 1"
        )
        await db.commit()
    async with db.execute("PRAGMA table_info(submissions)") as cur:
        sub_columns = {row["name"] for row in await cur.fetchall()}
    if "group_code" not in sub_columns:
        await db.execute(
            "ALTER TABLE submissions ADD COLUMN group_code TEXT NOT NULL DEFAULT ''"
        )
        await db.commit()
        log.info("схема обновлена: submissions.group_code")
    if "moodle_user_id" not in sub_columns:
        await db.execute("ALTER TABLE submissions ADD COLUMN moodle_user_id INTEGER")
        await db.commit()
        log.info("схема обновлена: submissions.moodle_user_id")
    if "moodle_username" not in sub_columns:
        await db.execute(
            "ALTER TABLE submissions ADD COLUMN moodle_username TEXT NOT NULL DEFAULT ''"
        )
        await db.commit()
        log.info("схема обновлена: submissions.moodle_username")

    async with db.execute("PRAGMA table_info(electives)") as cur:
        elective_columns = {row["name"] for row in await cur.fetchall()}
    if "image_url" not in elective_columns:
        await db.execute(
            "ALTER TABLE electives ADD COLUMN image_url TEXT NOT NULL DEFAULT ''"
        )
        await db.commit()
        log.info("схема обновлена: electives.image_url")

    async with db.execute("SELECT id, title, image_url FROM electives") as cur:
        rows = await cur.fetchall()
    updated = False
    for row in rows:
        if not row["image_url"]:
            cover = default_cover_for(row["title"])
            if cover:
                await db.execute(
                    "UPDATE electives SET image_url = ? WHERE id = ?",
                    (cover, int(row["id"])),
                )
                updated = True
    if updated:
        await db.commit()


async def init_db(path: Path | str) -> None:
    """Применяет схему и заполняет стартовые данные."""
    from app.db.seed import seed_database

    db = await connect(path)
    try:
        await db.executescript(SCHEMA)
        await db.commit()
        await _migrate(db)
        await seed_database(db)
    finally:
        await db.close()
