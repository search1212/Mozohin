"""Общие нормализаторы текста и времени."""

from __future__ import annotations

import re

_SPACES = re.compile(r"\s+")
_NAME_ALLOWED = re.compile(r"^[А-Яа-яЁёA-Za-z][А-Яа-яЁёA-Za-z\- ]*$")


def normalize_name(raw: str) -> str:
    """Нормализует ФИО для сравнения заявок."""
    text = (raw or "").strip().lower().replace("ё", "е")
    return _SPACES.sub(" ", text)


def clean_name(raw: str) -> str:
    """Приводит ФИО к виду «Фамилия Имя Отчество» с одним пробелом."""
    return _SPACES.sub(" ", (raw or "").strip())


def validate_name(raw: str) -> str:
    """Проверяет ФИО и возвращает очищенный вариант."""
    name = clean_name(raw)
    words = name.split(" ")
    if len(words) < 2 or len(name) > 150:
        raise ValueError("name_invalid")
    if not _NAME_ALLOWED.match(name):
        raise ValueError("name_invalid")
    return name


def shorten(text: str, limit: int = 180) -> str:
    """Обрезает текст по границе слова для кратких описаний."""
    text = _SPACES.sub(" ", (text or "").strip())
    if len(text) <= limit:
        return text
    cut = text[:limit].rsplit(" ", 1)[0]
    return cut.rstrip(" ,.;:") + "…"
