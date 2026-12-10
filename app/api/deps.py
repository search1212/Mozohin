"""Зависимости FastAPI: соединение с БД и проверка админ-сессии."""

from __future__ import annotations

from collections.abc import AsyncIterator

import aiosqlite
from fastapi import HTTPException, Request, status

from app.config import settings
from app.db.db import connect
from app.services.auth import ADMIN_COOKIE, is_admin


async def get_db() -> AsyncIterator[aiosqlite.Connection]:
    """Открывает отдельное соединение SQLite на время запроса (WAL + busy_timeout)."""
    db = await connect(settings.db_path)
    try:
        yield db
    finally:
        await db.close()


async def require_admin(request: Request) -> None:
    """Пускает только с валидной админ-сессией."""
    if not is_admin(request.cookies.get(ADMIN_COOKIE)):
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="unauthorized")
