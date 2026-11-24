"""Коды групп, учебный год и курс обучения."""

from __future__ import annotations

import time

import pytest

from app.db.seed import academic_year_start, course_number
from app.services.common import normalize_name, validate_name
from app.services.errors import ServiceError
from app.services.streams import parse_stream_code


def test_parse_stream_code() -> None:
    year, program = parse_stream_code("23-ИСбо")
    assert year == 2023
    assert program == "ИСбо"


def test_parse_stream_code_bad() -> None:
    with pytest.raises(ServiceError) as exc:
        parse_stream_code("ИС-23")
    assert exc.value.code == "stream_code_invalid"


def test_course_number() -> None:
    # ноябрь 2026: учебный год 2026/2027
    november_2026 = time.mktime((2026, 11, 24, 12, 0, 0, 0, 0, -1))
    assert academic_year_start(int(november_2026)) == 2026
    assert course_number(2023, int(november_2026)) == 4
    assert course_number(2024, int(november_2026)) == 3


def test_course_number_before_september() -> None:
    march_2026 = time.mktime((2026, 3, 10, 12, 0, 0, 0, 0, -1))
    assert academic_year_start(int(march_2026)) == 2025
    assert course_number(2023, int(march_2026)) == 3


def test_name_normalization() -> None:
    assert normalize_name("  Иванов  Иван Ёлкин ") == "иванов иван елкин"
    assert validate_name("Иванов Иван Иванович") == "Иванов Иван Иванович"
    with pytest.raises(ValueError):
        validate_name("Иванов")
    with pytest.raises(ValueError):
        validate_name("Иванов 123")
