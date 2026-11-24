"""Общие фикстуры тестов: временная база и приложение."""

from __future__ import annotations

from collections.abc import AsyncIterator

import pytest

from app.db.db import SCHEMA, connect


@pytest.fixture
async def db(tmp_path) -> AsyncIterator:
    """Чистая база со схемой, без стартовых данных."""
    path = tmp_path / "test.sqlite3"
    connection = await connect(path)
    await connection.executescript(SCHEMA)
    await connection.commit()
    try:
        yield connection
    finally:
        await connection.close()
