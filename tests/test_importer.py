"""Разбор текста и сохранение черновика импорта."""

from __future__ import annotations

from app.db import repo
from app.services.importer import heuristic_parse, normalize_items, save_items

SAMPLE = """1. Тестовый курс по данным
Курс знакомит с обработкой данных.
Основные темы курса:
- Введение.
- Визуализация.
Преподаватель — Иванов Иван Иванович.
Опыт работы в индустрии — 5 лет.

2. Курс для кафедры ИСТ (только для кафедры)
Курс предназначен для ликвидации академических задолженностей.
Преподаватель — Петров Пётр Петрович.
"""


def test_heuristic_parse() -> None:
    items = heuristic_parse(SAMPLE)
    assert len(items) == 2
    first, second = items

    assert first["title"] == "Тестовый курс по данным"
    assert "обработкой данных" in first["description"]
    assert first["teacher"] == "Иванов Иван Иванович"
    assert "5 лет" in first["teacher_bio"]
    assert first["is_active"] is True
    assert first["capacity"] > 0

    assert second["is_active"] is False
    assert second["notes"]


def test_normalize_items_bounds() -> None:
    items = normalize_items(
        [
            {"title": "Курс", "capacity": 9999, "min_capacity": 5000},
            {"title": "", "capacity": 10},
        ]
    )
    assert len(items) == 1
    assert items[0]["capacity"] == 500
    assert items[0]["min_capacity"] <= items[0]["capacity"]


async def test_save_items_skips_duplicates(db) -> None:
    stream_id = await repo.create_stream(
        db, code="24-ИСбо", entry_year=2024, program="ИСбо", title="", is_active=True
    )
    draft = [
        {
            "title": "Первый электив",
            "description": "Описание",
            "capacity": 30,
            "min_capacity": 0,
        },
        {
            "title": "первый ЭЛЕКТИВ",
            "description": "Дубликат",
            "capacity": 30,
            "min_capacity": 0,
        },
    ]
    result = await save_items(db, items=draft, stream_ids=[stream_id])
    assert result["created"] == 1
    assert result["skipped"][0]["reason"] == "duplicate"

    electives = await repo.list_electives(db)
    assert len(electives) == 1
    assert electives[0]["streams"][0]["stream_id"] == stream_id

    again = await save_items(db, items=draft, stream_ids=[stream_id])
    assert again["created"] == 0
    assert len(again["skipped"]) == 2
