"""Точка входа: FastAPI-приложение сервиса выбора элективов."""

from __future__ import annotations

import logging
from collections.abc import AsyncIterator, Awaitable, Callable
from contextlib import asynccontextmanager

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse, Response
from fastapi.staticfiles import StaticFiles

from app.api.routers import admin, public
from app.config import settings
from app.db.db import connect, init_db
from app.services.errors import ServiceError
from app.templating import STATIC_DIR


def configure_logging() -> None:
    logging.basicConfig(
        level=getattr(logging, settings.log_level.upper(), logging.INFO),
        format="%(asctime)s | %(levelname)s | %(name)s | %(message)s",
    )


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncIterator[None]:
    """Готовит базу и одно соединение на процесс."""
    configure_logging()
    log = logging.getLogger(__name__)
    await init_db(settings.db_path)
    app.state.db = await connect(settings.db_path)
    log.info("сервис запущен, база: %s", settings.db_path)
    try:
        yield
    finally:
        await app.state.db.close()
        log.info("соединение с базой закрыто")


app = FastAPI(title=settings.app_title, lifespan=lifespan)


@app.middleware("http")
async def static_no_cache(
    request: Request, call_next: Callable[[Request], Awaitable[Response]]
) -> Response:
    """Не даём браузеру залипать на старых css/js после правок."""
    response = await call_next(request)
    content_type = response.headers.get("content-type", "")
    if request.url.path.startswith("/static/") or content_type.startswith("text/html"):
        response.headers["Cache-Control"] = "no-store"
    return response


app.mount("/static", StaticFiles(directory=str(STATIC_DIR)), name="static")


@app.exception_handler(ServiceError)
async def handle_service_error(request: Request, exc: ServiceError) -> JSONResponse:
    logging.getLogger(__name__).info("ошибка %s: %s", exc.code, exc.message)
    return JSONResponse(status_code=exc.status, content={"detail": exc.code})


@app.get("/healthz")
async def healthz() -> dict:
    return {"status": "ok"}


app.include_router(public.router)
app.include_router(admin.router)
