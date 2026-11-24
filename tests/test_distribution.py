"""Алгоритм распределения: квоты, приоритеты, отмена и лист ожидания."""

from __future__ import annotations

from app.db import repo
from app.services.distribution import run_distribution


async def _base(db) -> tuple[int, int]:
    stream_id = await repo.create_stream(
        db, code="24-ИСбо", entry_year=2024, program="ИСбо", title="", is_active=True
    )
    campaign_id = await repo.create_campaign(
        db, title="Тест", opens_at=0, closes_at=10**10, status="open"
    )
    return stream_id, campaign_id


async def _elective(db, stream_id: int, title: str, capacity: int, min_capacity: int = 0) -> int:
    elective_id = await repo.create_elective(
        db,
        {"title": title, "capacity": capacity, "min_capacity": min_capacity, "is_active": 1},
    )
    await repo.set_elective_streams(db, elective_id, [{"stream_id": stream_id, "capacity": None}])
    return elective_id


async def _student(db, campaign_id: int, stream_id: int, name: str, priorities: list[int]) -> int:
    submission_id, _ = await repo.upsert_submission(
        db,
        campaign_id=campaign_id,
        stream_id=stream_id,
        full_name=name,
        normalized_name=name.lower(),
    )
    await repo.set_priorities(db, submission_id, priorities)
    return submission_id


async def _assignment(db, submission_id: int) -> dict:
    row = await repo.get_assignment(db, submission_id)
    assert row is not None
    return row


async def test_capacity_is_respected(db) -> None:
    stream_id, campaign_id = await _base(db)
    a = await _elective(db, stream_id, "A", capacity=2)
    b = await _elective(db, stream_id, "B", capacity=10)
    c = await _elective(db, stream_id, "C", capacity=10)

    first = await _student(db, campaign_id, stream_id, "Студент Один", [a, b, c])
    second = await _student(db, campaign_id, stream_id, "Студент Два", [a, b, c])
    third = await _student(db, campaign_id, stream_id, "Студент Три", [a, b, c])

    summary = await run_distribution(db, campaign_id)
    assert summary["assigned"] == 3
    assert summary["waitlist"] == 0

    assert (await _assignment(db, first))["elective_id"] == a
    assert (await _assignment(db, second))["elective_id"] == a
    overflow = await _assignment(db, third)
    assert overflow["elective_id"] == b
    assert overflow["priority"] == 2


async def test_waitlist_when_all_full(db) -> None:
    stream_id, campaign_id = await _base(db)
    a = await _elective(db, stream_id, "A", capacity=1)
    b = await _elective(db, stream_id, "B", capacity=1)
    c = await _elective(db, stream_id, "C", capacity=1)

    await _student(db, campaign_id, stream_id, "Первый Студент", [a, b, c])
    await _student(db, campaign_id, stream_id, "Второй Студент", [a, b, c])
    await _student(db, campaign_id, stream_id, "Третий Студент", [a, b, c])
    await _student(db, campaign_id, stream_id, "Четвёртый Студент", [a, b, c])

    summary = await run_distribution(db, campaign_id)
    assert summary["assigned"] == 3
    assert summary["waitlist"] == 1
    assert summary["by_priority"] == {1: 1, 2: 1, 3: 1}


async def test_min_capacity_cancels_elective(db) -> None:
    stream_id, campaign_id = await _base(db)
    a = await _elective(db, stream_id, "A", capacity=10, min_capacity=3)
    b = await _elective(db, stream_id, "B", capacity=10)
    c = await _elective(db, stream_id, "C", capacity=10)

    first = await _student(db, campaign_id, stream_id, "Первый Студент", [a, b, c])
    second = await _student(db, campaign_id, stream_id, "Второй Студент", [a, b, c])

    summary = await run_distribution(db, campaign_id)
    assert [item["elective_id"] for item in summary["cancelled"]] == [a]
    assert (await _assignment(db, first))["elective_id"] == b
    assert (await _assignment(db, second))["elective_id"] == b
    assert summary["waitlist"] == 0


async def test_stream_scoped_capacity(db) -> None:
    stream_one, campaign_id = await _base(db)
    stream_two = await repo.create_stream(
        db, code="24-ИБбо", entry_year=2024, program="ИБбо", title="", is_active=True
    )
    elective_id = await repo.create_elective(
        db, {"title": "Общий", "capacity": 30, "min_capacity": 0, "is_active": 1}
    )
    await repo.set_elective_streams(
        db,
        elective_id,
        [
            {"stream_id": stream_one, "capacity": 1},
            {"stream_id": stream_two, "capacity": 1},
        ],
    )
    other = await repo.create_elective(
        db, {"title": "Запасной", "capacity": 10, "min_capacity": 0, "is_active": 1}
    )
    third_elective = await repo.create_elective(
        db, {"title": "Третий", "capacity": 10, "min_capacity": 0, "is_active": 1}
    )
    for elective in (other, third_elective):
        await repo.set_elective_streams(
            db,
            elective,
            [
                {"stream_id": stream_one, "capacity": None},
                {"stream_id": stream_two, "capacity": None},
            ],
        )

    first = await _student(
        db, campaign_id, stream_one, "Первый Студент", [elective_id, other, third_elective]
    )
    second = await _student(
        db, campaign_id, stream_one, "Второй Студент", [elective_id, other, third_elective]
    )
    third = await _student(
        db, campaign_id, stream_two, "Третий Студент", [elective_id, other, third_elective]
    )

    await run_distribution(db, campaign_id)

    assert (await _assignment(db, first))["elective_id"] == elective_id
    assert (await _assignment(db, second))["elective_id"] == other
    # второй поток имеет свою квоту и не конкурирует с первым
    assert (await _assignment(db, third))["elective_id"] == elective_id


async def test_distribution_is_idempotent(db) -> None:
    stream_id, campaign_id = await _base(db)
    a = await _elective(db, stream_id, "A", capacity=2)
    b = await _elective(db, stream_id, "B", capacity=2)
    c = await _elective(db, stream_id, "C", capacity=2)
    for index in range(3):
        await _student(db, campaign_id, stream_id, f"Студент {index}", [a, b, c])

    first_summary = await run_distribution(db, campaign_id)
    first_rows = [
        (row["submission_id"], row["elective_id"], row["priority"])
        for row in await repo.list_assignments(db, campaign_id)
    ]

    second_summary = await run_distribution(db, campaign_id)
    second_rows = [
        (row["submission_id"], row["elective_id"], row["priority"])
        for row in await repo.list_assignments(db, campaign_id)
    ]

    assert first_rows == second_rows
    assert first_summary["assigned"] == second_summary["assigned"]
