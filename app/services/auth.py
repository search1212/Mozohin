"""Подпись cookie и проверка админского пароля."""

from __future__ import annotations

import hashlib
import hmac

from app.config import settings

ADMIN_COOKIE = "admin_session"
STUDENT_COOKIE = "elective_sid"
ADMIN_SUBJECT = "admin"


def _signature(value: str) -> str:
    return hmac.new(
        settings.secret_key.encode("utf-8"), value.encode("utf-8"), hashlib.sha256
    ).hexdigest()[:40]


def sign(value: str) -> str:
    """Подписывает значение: `<value>.<hmac>`."""
    return f"{value}.{_signature(value)}"


def unsign(token: str | None) -> str | None:
    """Возвращает исходное значение, если подпись сходится."""
    if not token or "." not in token:
        return None
    value, signature = token.rsplit(".", 1)
    if hmac.compare_digest(signature, _signature(value)):
        return value
    return None


def check_password(password: str) -> bool:
    """Сравнение с паролем из конфига без утечки по времени."""
    return hmac.compare_digest((password or "").strip(), settings.admin_password)


def admin_token() -> str:
    return sign(ADMIN_SUBJECT)


def is_admin(token: str | None) -> bool:
    return unsign(token) == ADMIN_SUBJECT


def student_token(submission_id: int) -> str:
    return sign(f"sid:{submission_id}")


def student_id(token: str | None) -> int | None:
    value = unsign(token)
    if not value or not value.startswith("sid:"):
        return None
    try:
        return int(value[4:])
    except ValueError:
        return None
