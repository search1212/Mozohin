"""Подпись cookie, токенов СДО, проверка админского пароля и защита входа от перебора."""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import time
from collections import defaultdict
from typing import Any

from fastapi import Request

from app.config import settings

ADMIN_COOKIE = "admin_session"
STUDENT_COOKIE = "elective_sid"
SDO_SESSION_COOKIE = "elective_sdo"
ADMIN_SUBJECT = "admin"

LOGIN_WINDOW_SECONDS = 60.0
LOGIN_MAX_ATTEMPTS = 5
_failed_logins: dict[str, list[float]] = defaultdict(list)

CHOICE_WINDOW_SECONDS = 60.0
CHOICE_MAX_ATTEMPTS = 10
_choice_actions: dict[str, list[float]] = defaultdict(list)


def cookie_secure(request: Request) -> bool:
    """Определяет флаг Secure для cookie (автоматически по HTTPS или из конфига)."""
    mode = (settings.cookie_secure or "auto").strip().lower()
    if mode in {"1", "true", "yes", "on"}:
        return True
    if mode in {"0", "false", "no", "off"}:
        return False
    proto = request.headers.get("x-forwarded-proto", request.url.scheme)
    return proto.split(",")[0].strip().lower() == "https"


def client_ip(request: Request) -> str:
    forwarded = request.headers.get("x-forwarded-for", "").split(",")[0].strip()
    if forwarded:
        return forwarded
    return request.client.host if request.client else "unknown"


def is_login_rate_limited(ip: str, *, now_ts: float | None = None) -> bool:
    current = now_ts if now_ts is not None else time.monotonic()
    recent = [ts for ts in _failed_logins.get(ip, []) if current - ts < LOGIN_WINDOW_SECONDS]
    if recent:
        _failed_logins[ip] = recent
    else:
        _failed_logins.pop(ip, None)
    return len(recent) >= LOGIN_MAX_ATTEMPTS


def record_login_failure(ip: str, *, now_ts: float | None = None) -> None:
    current = now_ts if now_ts is not None else time.monotonic()
    recent = [ts for ts in _failed_logins.get(ip, []) if current - ts < LOGIN_WINDOW_SECONDS]
    recent.append(current)
    _failed_logins[ip] = recent


def clear_login_failures(ip: str) -> None:
    _failed_logins.pop(ip, None)


def is_choice_rate_limited(key: str, *, now_ts: float | None = None) -> bool:
    """Проверяет лимит частоты смены выбора/отмены/вишлиста для защиты от флуда."""
    current = now_ts if now_ts is not None else time.monotonic()
    recent = [ts for ts in _choice_actions.get(key, []) if current - ts < CHOICE_WINDOW_SECONDS]
    if recent:
        _choice_actions[key] = recent
    else:
        _choice_actions.pop(key, None)
    return len(recent) >= CHOICE_MAX_ATTEMPTS


def record_choice_action(key: str, *, now_ts: float | None = None) -> None:
    current = now_ts if now_ts is not None else time.monotonic()
    recent = [ts for ts in _choice_actions.get(key, []) if current - ts < CHOICE_WINDOW_SECONDS]
    recent.append(current)
    _choice_actions[key] = recent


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


def encode_signed_payload(kind: str, data: dict[str, Any], ttl_seconds: int) -> str:
    """Кодирует словарь с типом и сроком действия в HMAC-подписанный токен."""
    payload = {
        "k": kind,
        "exp": int(time.time()) + ttl_seconds,
        "d": data,
    }
    raw = json.dumps(payload, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    b64 = base64.urlsafe_b64encode(raw).decode("ascii").rstrip("=")
    return sign(b64)


def decode_signed_payload(kind: str, token: str | None) -> dict[str, Any] | None:
    """Проверяет подпись, тип и срок действия подписанного токена."""
    b64 = unsign(token)
    if not b64:
        return None
    try:
        padded = b64 + "=" * (-len(b64) % 4)
        payload = json.loads(base64.urlsafe_b64decode(padded).decode("utf-8"))
    except (ValueError, json.JSONDecodeError):
        return None
    if not isinstance(payload, dict) or payload.get("k") != kind:
        return None
    exp = payload.get("exp")
    if not isinstance(exp, int) or exp < int(time.time()):
        return None
    data = payload.get("d")
    return data if isinstance(data, dict) else None


def sdo_session_token(student: dict[str, Any]) -> str:
    """Подписанная cookie СДО-сессии студента (30 дней)."""
    return encode_signed_payload("sdo_session", student, ttl_seconds=30 * 86400)


def parse_sdo_session(token: str | None) -> dict[str, Any] | None:
    data = decode_signed_payload("sdo_session", token)
    if not data:
        return None
    if not data.get("full_name") or not data.get("stream_id"):
        return None
    return data


def sdo_ticket_token(profile: dict[str, Any]) -> str:
    """Краткоживущий (10 минут) тикет для доуказания группы, если её нет в СДО."""
    return encode_signed_payload("sdo_ticket", profile, ttl_seconds=600)


def parse_sdo_ticket(token: str | None) -> dict[str, Any] | None:
    data = decode_signed_payload("sdo_ticket", token)
    if not data or not data.get("full_name"):
        return None
    return data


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
