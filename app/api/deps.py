"""Зависимости FastAPI: соединение с БД и проверка админ-сессии."""

from __future__ import annotations

from collections.abc import AsyncIterator

import aiosqlite
from fastapi import HTTPException, Request, status

from app.services.auth import ADMIN_COOKIE, is_admin


async def get_db(request: Request) -> AsyncIterator[aiosqlite.Connection]:
    """Отдаёт соединение из состояния приложения."""
    yield request.app.state.db


async def require_admin(request: Request) -> None:
    """Пускает только с валидной админ-сессией."""
    if not is_admin(request.cookies.get(ADMIN_COOKIE)):
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="unauthorized")
