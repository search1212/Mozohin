"""Распределение студентов по элективам с учётом квот."""

from __future__ import annotations

import logging
from collections.abc import Iterable

import aiosqlite

from app.db import repo

log = logging.getLogger(__name__)

MAX_CANCEL_ITERATIONS = 5


class _Seats:
    """Учёт занятых мест: по элективу целиком или внутри потока."""

    def __init__(self, electives: dict[int, dict], links: dict[int, dict[int, int | None]]) -> None:
        self._electives = electives
        self._links = links
        self._global: dict[int, int] = {}
        self._by_stream: dict[tuple[int, int], int] = {}

    def mode(self, elective_id: int, stream_id: int) -> tuple[str, int] | None:
        elective = self._electives.get(elective_id)
        if not elective:
            return None
        limit = self._links.get(elective_id, {}).get(stream_id)
        if limit is None:
            return "global", int(elective["capacity"])
        return "stream", int(limit)

    def take(self, elective_id: int, stream_id: int) -> None:
        resolved = self.mode(elective_id, stream_id)
        if resolved is None:
            return
        kind, _ = resolved
        if kind == "global":
            self._global[elective_id] = self._global.get(elective_id, 0) + 1
        else:
            key = (elective_id, stream_id)
            self._by_stream[key] = self._by_stream.get(key, 0) + 1

    def available(self, elective_id: int, stream_id: int) -> bool:
        resolved = self.mode(elective_id, stream_id)
        if resolved is None:
            return False
        kind, limit = resolved
        if kind == "global":
            return self._global.get(elective_id, 0) < limit
        return self._by_stream.get((elective_id, stream_id), 0) < limit


def _build_maps(
    submissions: Iterable[dict],
    priorities: Iterable[dict],
    electives: list[dict],
) -> tuple[dict[int, dict[int, int]], dict[int, dict], dict[int, dict[int, int | None]]]:
    prio_map: dict[int, dict[int, int]] = {}
    for row in priorities:
        prio_map.setdefault(int(row["submission_id"]), {})[int(row["priority"])] = int(
            row["elective_id"]
        )
    elective_map = {int(elective["id"]): elective for elective in electives}
    links: dict[int, dict[int, int | None]] = {}
    for elective in electives:
        links[int(elective["id"])] = {
            int(link["stream_id"]): link["capacity"] for link in elective.get("streams", [])
        }
    return prio_map, elective_map, links


def _solve(
    submissions: list[dict],
    prio_map: dict[int, dict[int, int]],
    electives: dict[int, dict],
    links: dict[int, dict[int, int | None]],
    baseline: dict[int, tuple[int, int | None]],
    manual_ids: set[int],
    cancelled: set[int],
) -> tuple[dict[int, tuple[int, int | None]], _Seats]:
    seats = _Seats(electives, links)
    placed: dict[int, tuple[int, int | None]] = {}

    stream_of = {int(sub["id"]): int(sub["stream_id"]) for sub in submissions}

    for submission_id, (elective_id, priority) in baseline.items():
        placed[submission_id] = (elective_id, priority)
        seats.take(elective_id, stream_of.get(submission_id, 0))

    ordered = sorted(submissions, key=lambda sub: (int(sub["created_at"]), int(sub["id"])))
    for priority in (1, 2, 3):
        for submission in ordered:
            submission_id = int(submission["id"])
            if submission_id in placed or submission_id in manual_ids:
                continue
            elective_id = prio_map.get(submission_id, {}).get(priority)
            if elective_id is None or elective_id in cancelled:
                continue
            stream_id = int(submission["stream_id"])
            if seats.available(elective_id, stream_id):
                placed[submission_id] = (elective_id, priority)
                seats.take(elective_id, stream_id)
    return placed, seats


def _enrolled_by_elective(placed: dict[int, tuple[int, int | None]]) -> dict[int, int]:
    counts: dict[int, int] = {}
    for elective_id, _priority in placed.values():
        counts[elective_id] = counts.get(elective_id, 0) + 1
    return counts


async def run_distribution(db: aiosqlite.Connection, campaign_id: int) -> dict:
    """Пересчитывает распределение кампании и сохраняет журнал запуска."""
    campaign = await repo.get_campaign(db, campaign_id)
    if not campaign:
        raise ValueError("campaign_not_found")

    submissions = await repo.list_submissions(db, campaign_id)
    priorities = await repo.campaign_priorities(db, campaign_id)
    electives = await repo.list_electives(db)

    prio_map, elective_map, links = _build_maps(submissions, priorities, electives)

    await repo.clear_assignments(db, campaign_id, keep_manual=True)
    manual_rows = await repo.list_assignments(db, campaign_id)
    manual_ids = {int(row["submission_id"]) for row in manual_rows}
    baseline: dict[int, tuple[int, int | None]] = {}
    for row in manual_rows:
        if row["status"] == "assigned" and row["elective_id"]:
            baseline[int(row["submission_id"])] = (
                int(row["elective_id"]),
                row["priority"],
            )

    cancelled: set[int] = set()
    placed: dict[int, tuple[int, int | None]] = {}
    for _ in range(MAX_CANCEL_ITERATIONS):
        placed, _seats = _solve(
            submissions, prio_map, elective_map, links, baseline, manual_ids, cancelled
        )
        enrolled = _enrolled_by_elective(placed)
        low = {
            elective_id
            for elective_id, elective in elective_map.items()
            if int(elective["min_capacity"]) > 0
            and enrolled.get(elective_id, 0) < int(elective["min_capacity"])
        }
        new_cancelled = low - cancelled
        if not new_cancelled:
            break
        cancelled |= new_cancelled
        log.info(
            "кампания %s: отменены элективы %s (ниже минимального набора)",
            campaign_id,
            sorted(new_cancelled),
        )
    else:
        placed, _seats = _solve(
            submissions, prio_map, elective_map, links, baseline, manual_ids, cancelled
        )

    enrolled = _enrolled_by_elective(placed)
    by_priority: dict[int, int] = {1: 0, 2: 0, 3: 0}
    for submission in submissions:
        submission_id = int(submission["id"])
        if submission_id in manual_ids:
            continue
        if submission_id in placed:
            elective_id, priority = placed[submission_id]
            await repo.upsert_assignment(
                db,
                campaign_id=campaign_id,
                submission_id=submission_id,
                elective_id=elective_id,
                priority=priority,
                status="assigned",
                is_manual=False,
            )
            if priority in by_priority:
                by_priority[int(priority)] += 1
        else:
            await repo.upsert_assignment(
                db,
                campaign_id=campaign_id,
                submission_id=submission_id,
                elective_id=None,
                priority=None,
                status="waitlist",
                is_manual=False,
            )

    manual_assigned = len(baseline)
    waitlist = sum(1 for submission in submissions if int(submission["id"]) not in placed)
    summary = {
        "campaign_id": campaign_id,
        "submissions": len(submissions),
        "manual": manual_assigned,
        "assigned": len(placed),
        "waitlist": waitlist,
        "by_priority": by_priority,
        "cancelled": [
            {
                "elective_id": elective_id,
                "title": elective_map[elective_id]["title"],
                "enrolled": enrolled.get(elective_id, 0),
                "min_capacity": int(elective_map[elective_id]["min_capacity"]),
            }
            for elective_id in sorted(cancelled)
        ],
        "enrolled": [
            {
                "elective_id": elective_id,
                "enrolled": enrolled.get(elective_id, 0),
                "capacity": int(elective["capacity"]),
            }
            for elective_id, elective in elective_map.items()
        ],
    }
    await repo.save_distribution_run(db, campaign_id, summary)
    log.info(
        "кампания %s: распределено %s из %s, лист ожидания %s",
        campaign_id,
        len(placed),
        len(submissions),
        waitlist,
    )
    return summary
