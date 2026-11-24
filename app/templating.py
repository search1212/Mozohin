"""Общие шаблоны Jinja2 и фильтры."""

from __future__ import annotations

import time
from pathlib import Path

from fastapi.templating import Jinja2Templates

TEMPLATES_DIR = Path(__file__).resolve().parent / "templates"
STATIC_DIR = Path(__file__).resolve().parent / "static"

templates = Jinja2Templates(directory=str(TEMPLATES_DIR))


def format_ts(value: int | float | None) -> str:
    """Unix-время в читаемую дату."""
    if not value:
        return "—"
    return time.strftime("%d.%m.%Y %H:%M", time.localtime(int(value)))


def format_dt(value: int | float | None) -> str:
    """Unix-время в формате для input[type=datetime-local]."""
    if not value:
        return ""
    return time.strftime("%Y-%m-%dT%H:%M", time.localtime(int(value)))


templates.env.filters["ts"] = format_ts
templates.env.filters["dt"] = format_dt
