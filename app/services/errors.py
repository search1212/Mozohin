"""Ошибки бизнес-логики с кодами для API."""

from __future__ import annotations


class ServiceError(Exception):
    """Ожидаемая ошибка: код уходит клиенту, текст — в лог."""

    def __init__(self, code: str, message: str = "", status: int = 400) -> None:
        super().__init__(message or code)
        self.code = code
        self.message = message or code
        self.status = status
