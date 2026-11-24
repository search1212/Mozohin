"""Статистика кампании: распределение, лист ожидания, выгрузка CSV."""

from __future__ import annotations

import csv
import io
import logging

import aiosqlite

from app.db import repo
from app.services.errors import ServiceError

log = logging.getLogger(__name__)

CSV_HEADER = [
    "ФИО",
    "Поток",
    "Приоритет 1",
    "Приоритет 2",
    "Приоритет 3",
    "Итоговый электив",
    "Сработал приоритет",
    "Статус",
    "Ручное назначение",
]


def _stream_limits(elective: dict) -> list[dict]:
    return [
        {
            "stream_id": int(link["stream_id"]),
            "code": link["code"],
            "capacity": link["capacity"],
        }
        for link in elective.get("streams", [])
    ]


async def build_stats(db: aiosqlite.Connection, campaign_id: int) -> dict:
    campaign = await repo.get_campaign(db, campaign_id)
    if not campaign:
        raise ServiceError("campaign_not_found", "Кампания не найдена", status=404)

    submissions = await repo.list_submissions(db, campaign_id)
    priorities = await repo.campaign_priorities(db, campaign_id)
    assignments = await repo.list_assignments(db, campaign_id)
    electives = await repo.list_electives(db)

    prio_by_sub: dict[int, dict[int, str]] = {}
    for row in priorities:
        prio_by_sub.setdefault(int(row["submission_id"]), {})[int(row["priority"])] = row["title"]

    assign_by_sub = {int(row["submission_id"]): row for row in assignments}

    elective_rows: list[dict] = []
    for elective in electives:
        assigned = [row for row in assignments if row["elective_id"] == elective["id"]]
        if not assigned and (not elective["streams"] or not elective["is_active"]):
            continue
        by_priority = {1: 0, 2: 0, 3: 0}
        students: list[dict] = []
        for row in assigned:
            if row["status"] != "assigned":
                continue
            if row["priority"] in by_priority:
                by_priority[int(row["priority"])] += 1
            students.append(
                {
                    "submission_id": int(row["submission_id"]),
                    "full_name": row["full_name"],
                    "stream_id": int(row["stream_id"]),
                    "stream_code": row["stream_code"],
                    "priority": row["priority"],
                    "is_manual": bool(row["is_manual"]),
                }
            )
        students.sort(key=lambda item: item["full_name"])
        enrolled = len(students)
        cancelled = int(elective["min_capacity"]) > 0 and enrolled < int(elective["min_capacity"])
        elective_rows.append(
            {
                "id": int(elective["id"]),
                "title": elective["title"],
                "teacher": elective["teacher"],
                "capacity": int(elective["capacity"]),
                "min_capacity": int(elective["min_capacity"]),
                "enrolled": enrolled,
                "remaining": max(0, int(elective["capacity"]) - enrolled),
                "by_priority": by_priority,
                "students": students,
                "cancelled": cancelled,
                "is_active": bool(elective["is_active"]),
                "streams": _stream_limits(elective),
            }
        )

    waitlist: list[dict] = []
    by_priority_total = {1: 0, 2: 0, 3: 0}
    for submission in submissions:
        submission_id = int(submission["id"])
        assignment = assign_by_sub.get(submission_id)
        if (
            assignment
            and assignment["status"] == "assigned"
            and assignment["priority"]
            in {
                1,
                2,
                3,
            }
        ):
            by_priority_total[int(assignment["priority"])] += 1
        if not assignment or assignment["status"] != "assigned":
            waitlist.append(
                {
                    "submission_id": submission_id,
                    "full_name": submission["full_name"],
                    "stream_id": int(submission["stream_id"]),
                    "stream_code": submission["stream_code"],
                    "priorities": [
                        {
                            "priority": priority,
                            "title": title,
                        }
                        for priority, title in sorted(prio_by_sub.get(submission_id, {}).items())
                    ],
                }
            )

    by_stream: dict[str, dict] = {}
    for submission in submissions:
        code = submission["stream_code"]
        entry = by_stream.setdefault(code, {"code": code, "submissions": 0, "assigned": 0})
        entry["submissions"] += 1
        assignment = assign_by_sub.get(int(submission["id"]))
        if assignment and assignment["status"] == "assigned":
            entry["assigned"] += 1

    run = await repo.latest_distribution_run(db, campaign_id)
    return {
        "campaign": {**campaign, "submissions": len(submissions)},
        "electives": sorted(elective_rows, key=lambda row: (-row["enrolled"], row["title"])),
        "waitlist": sorted(waitlist, key=lambda row: row["full_name"]),
        "totals": {
            "submissions": len(submissions),
            "assigned": len(assignments) - len(waitlist),
            "waitlist": len(waitlist),
            "by_priority": by_priority_total,
            "manual": sum(1 for row in assignments if row["is_manual"]),
        },
        "by_stream": sorted(by_stream.values(), key=lambda row: row["code"]),
        "last_run": (run["summary"] if run else None),
        "last_run_at": (run["created_at"] if run else None),
    }


async def build_csv(db: aiosqlite.Connection, campaign_id: int) -> str:
    stats = await build_stats(db, campaign_id)
    submissions = await repo.list_submissions(db, campaign_id)
    priorities = await repo.campaign_priorities(db, campaign_id)
    assignments = await repo.list_assignments(db, campaign_id)

    prio_by_sub: dict[int, dict[int, str]] = {}
    for row in priorities:
        prio_by_sub.setdefault(int(row["submission_id"]), {})[int(row["priority"])] = row["title"]
    assign_by_sub = {int(row["submission_id"]): row for row in assignments}

    buffer = io.StringIO()
    writer = csv.writer(buffer, delimiter=";", lineterminator="\r\n")
    writer.writerow(CSV_HEADER)
    for submission in submissions:
        submission_id = int(submission["id"])
        titles = prio_by_sub.get(submission_id, {})
        assignment = assign_by_sub.get(submission_id)
        status = "лист ожидания"
        final = ""
        priority_text = ""
        manual = ""
        if assignment and assignment["status"] == "assigned":
            status = "распределён"
            final = assignment["elective_title"] or ""
            priority_text = str(assignment["priority"] or "")
            manual = "да" if assignment["is_manual"] else "нет"
        writer.writerow(
            [
                submission["full_name"],
                submission["stream_code"],
                titles.get(1, ""),
                titles.get(2, ""),
                titles.get(3, ""),
                final,
                priority_text,
                status,
                manual,
            ]
        )
    writer.writerow([])
    writer.writerow(["ИТОГО", stats["campaign"]["title"]])
    writer.writerow(["заявок", stats["totals"]["submissions"]])
    writer.writerow(["распределено", stats["totals"]["assigned"]])
    writer.writerow(["лист ожидания", stats["totals"]["waitlist"]])
    for priority, count in stats["totals"]["by_priority"].items():
        writer.writerow([f"получили приоритет {priority}", count])
    return buffer.getvalue()
