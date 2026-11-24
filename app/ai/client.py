"""Клиент OpenRouter: один вызов, ретраи, ключ не попадает в логи."""

from __future__ import annotations

import asyncio
import logging

import aiohttp

from app.config import settings

log = logging.getLogger(__name__)

RETRY_STATUS = {429, 500, 502, 503, 504}


class AIUnavailable(Exception):
    """Модель не ответила — вызывающий код уходит в фолбэк."""


async def complete(messages: list[dict]) -> tuple[str, str]:
    """Возвращает (текст ответа, модель). Бросает AIUnavailable после ретраев."""
    if not settings.ai_enabled:
        raise AIUnavailable("ключ OpenRouter не задан")

    payload = {
        "model": settings.openrouter_model,
        "messages": messages,
        "temperature": settings.ai_temperature,
        "max_tokens": settings.ai_max_tokens,
    }
    headers = {
        "Authorization": f"Bearer {settings.openrouter_key}",
        "Content-Type": "application/json",
        "HTTP-Referer": "https://itschool.kosgos.ru",
        "X-Title": "Electives KSU",
    }

    last_error: Exception | None = None
    for attempt in range(3):
        try:
            timeout = aiohttp.ClientTimeout(total=settings.ai_timeout)
            async with aiohttp.ClientSession(timeout=timeout) as session:
                async with session.post(
                    f"{settings.openrouter_url}/chat/completions",
                    json=payload,
                    headers=headers,
                ) as response:
                    if response.status in RETRY_STATUS:
                        raise aiohttp.ClientResponseError(
                            response.request_info,
                            response.history,
                            status=response.status,
                        )
                    if response.status >= 400:
                        body = await response.text()
                        raise AIUnavailable(f"HTTP {response.status}: {body[:200]}")
                    data = await response.json()
            content = (data["choices"][0]["message"].get("content") or "").strip()
            if not content:
                raise AIUnavailable("пустой ответ модели")
            return content, settings.openrouter_model
        except (TimeoutError, aiohttp.ClientError, KeyError, IndexError) as exc:
            last_error = exc
            log.warning("openrouter, попытка %s: %s", attempt + 1, exc)
            await asyncio.sleep(1.5**attempt)
        except AIUnavailable:
            raise

    raise AIUnavailable(f"модель недоступна: {last_error}")
