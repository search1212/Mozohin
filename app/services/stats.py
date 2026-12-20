"""Статистика кампании: распределение, живые выборы, лист ожидания, выгрузка CSV."""

from __future__ import annotations

import csv
import io
import logging

import aiosqlite

from app.db import repo
from app.services.campaigns import STATUS_LABELS
from app.services.errors import ServiceError

log = logging.getLogger(__name__)

CSV_HEADER = [
    "ФИО",
    "Группа / Поток",
    "Логин СДО",
    "Выбранный электив",
    "Итоговый электив",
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
    electives = await repo.list_electives(
        db, campaign_id=campaign_id, campaign_status=str(campaign["status"])
    )

    is_preliminary = campaign["status"] != "closed" and not assignments

    prio_by_sub: dict[int, dict[int, str]] = {}
    choice_id_by_sub: dict[int, int] = {}
    for row in priorities:
        sub_id = int(row["submission_id"])
        prio = int(row["priority"])
        prio_by_sub.setdefault(sub_id, {})[prio] = row["title"]
        if prio == 1:
            choice_id_by_sub[sub_id] = int(row["elective_id"])

    assign_by_sub = {int(row["submission_id"]): row for row in assignments}
    sub_by_id = {int(row["id"]): row for row in submissions}

    elective_rows: list[dict] = []
    for elective in electives:
        elective_id = int(elective["id"])
        by_priority = {1: 0, 2: 0, 3: 0}
        students: list[dict] = []

        if is_preliminary:
            chosen = [
                sub for sub in submissions if choice_id_by_sub.get(int(sub["id"])) == elective_id
            ]
            if not chosen and (not elective["streams"] or not elective["is_active"]):
                continue
            for sub in chosen:
                by_priority[1] += 1
                students.append(
                    {
                        "submission_id": int(sub["id"]),
                        "full_name": sub["full_name"],
                        "moodle_username": sub.get("moodle_username") or "",
                        "group_code": sub.get("group_code") or sub["stream_code"],
                        "stream_id": int(sub["stream_id"]),
                        "stream_code": sub["stream_code"],
                        "priority": 1,
                        "is_manual": False,
                    }
                )
        else:
            assigned = [row for row in assignments if row["elective_id"] == elective_id]
            if not assigned and (not elective["streams"] or not elective["is_active"]):
                continue
            for row in assigned:
                if row["status"] != "assigned":
                    continue
                if row["priority"] in by_priority:
                    by_priority[int(row["priority"])] += 1
                sub_info = sub_by_id.get(int(row["submission_id"]), {})
                students.append(
                    {
                        "submission_id": int(row["submission_id"]),
                        "full_name": row["full_name"],
                        "moodle_username": row.get("moodle_username")
                        or sub_info.get("moodle_username")
                        or "",
                        "group_code": sub_info.get("group_code") or row["stream_code"],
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
                "id": elective_id,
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
    assigned_total = 0

    for submission in submissions:
        submission_id = int(submission["id"])
        if is_preliminary:
            if submission_id in choice_id_by_sub:
                by_priority_total[1] += 1
                assigned_total += 1
            else:
                waitlist.append(
                    {
                        "submission_id": submission_id,
                        "full_name": submission["full_name"],
                        "moodle_username": submission.get("moodle_username") or "",
                        "group_code": submission.get("group_code") or submission["stream_code"],
                        "stream_id": int(submission["stream_id"]),
                        "stream_code": submission["stream_code"],
                        "priorities": [],
                    }
                )
        else:
            assignment = assign_by_sub.get(submission_id)
            if assignment and assignment["status"] == "assigned":
                assigned_total += 1
                if assignment["priority"] in {1, 2, 3}:
                    by_priority_total[int(assignment["priority"])] += 1
            else:
                waitlist.append(
                    {
                        "submission_id": submission_id,
                        "full_name": submission["full_name"],
                        "moodle_username": submission.get("moodle_username") or "",
                        "group_code": submission.get("group_code") or submission["stream_code"],
                        "stream_id": int(submission["stream_id"]),
                        "stream_code": submission["stream_code"],
                        "priorities": [
                            {"priority": priority, "title": title}
                            for priority, title in sorted(
                                prio_by_sub.get(submission_id, {}).items()
                            )
                        ],
                    }
                )

    by_stream: dict[str, dict] = {}
    for submission in submissions:
        code = submission["stream_code"]
        sub_id = int(submission["id"])
        entry = by_stream.setdefault(code, {"code": code, "submissions": 0, "assigned": 0})
        entry["submissions"] += 1
        if is_preliminary:
            if sub_id in choice_id_by_sub:
                entry["assigned"] += 1
        else:
            assignment = assign_by_sub.get(sub_id)
            if assignment and assignment["status"] == "assigned":
                entry["assigned"] += 1

    run = await repo.latest_distribution_run(db, campaign_id)
    return {
        "campaign": {
            **campaign,
            "status_label": STATUS_LABELS.get(campaign["status"], campaign["status"]),
            "submissions": len(submissions),
        },
        "is_preliminary": is_preliminary,
        "electives": sorted(elective_rows, key=lambda row: (-row["enrolled"], row["title"])),
        "waitlist": sorted(waitlist, key=lambda row: row["full_name"]),
        "totals": {
            "submissions": len(submissions),
            "assigned": assigned_total,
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
    is_preliminary = bool(stats.get("is_preliminary"))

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
        group_display = submission.get("group_code") or submission["stream_code"]
        if is_preliminary:
            chosen = titles.get(1, "")
            status = "выбран (идёт приём)" if chosen else "не выбран"
            final = chosen
            manual = "нет"
        else:
            assignment = assign_by_sub.get(submission_id)
            status = "лист ожидания"
            final = ""
            manual = ""
            if assignment and assignment["status"] == "assigned":
                status = "распределён"
                final = assignment["elective_title"] or ""
                manual = "да" if assignment["is_manual"] else "нет"
        writer.writerow(
            [
                submission["full_name"],
                group_display,
                submission.get("moodle_username") or "",
                titles.get(1, ""),
                final,
                status,
                manual,
            ]
        )
    writer.writerow([])
    writer.writerow(["ИТОГО", stats["campaign"]["title"]])
    writer.writerow(["заявок", stats["totals"]["submissions"]])
    writer.writerow(
        ["выбрано" if is_preliminary else "распределено", stats["totals"]["assigned"]]
    )
    writer.writerow(["лист ожидания", stats["totals"]["waitlist"]])
    return buffer.getvalue()


def _safe_sheet_title(title: str, existing: set[str]) -> str:
    """Формирует корректное уникальное имя листа Excel (до 31 символа)."""
    cleaned = "".join(ch if ch not in r'\/?*:[]:' else " " for ch in title).strip() or "Лист"
    base = cleaned[:31]
    candidate = base
    idx = 2
    while candidate in existing:
        suffix = f" ({idx})"
        candidate = f"{base[: 31 - len(suffix)]}{suffix}"
        idx += 1
    existing.add(candidate)
    return candidate


async def build_xlsx(db: aiosqlite.Connection, campaign_id: int) -> bytes:
    """Формирует структурированный Excel-отчёт (.xlsx) по кампании."""
    import io

    from openpyxl import Workbook
    from openpyxl.styles import Font, PatternFill

    stats = await build_stats(db, campaign_id)
    wishlist_items = await repo.list_wishlist_by_campaign(db, campaign_id)
    wishlist_by_elective: dict[int, int] = {}
    for item in wishlist_items:
        eid = int(item["elective_id"])
        wishlist_by_elective[eid] = wishlist_by_elective.get(eid, 0) + 1

    wb = Workbook()
    ws_summary = wb.active
    ws_summary.title = "Сводка"

    header_font = Font(bold=True, color="FFFFFF")
    header_fill = PatternFill(start_color="0A2463", end_color="0A2463", fill_type="solid")
    bold_font = Font(bold=True)

    ws_summary.append(["Кампания", stats["campaign"]["title"]])
    ws_summary.append(["Статус", stats["campaign"]["status"]])
    ws_summary.append(["Всего заявок", stats["totals"]["submissions"]])
    ws_summary.append(["Зачислено / выбрано", stats["totals"]["assigned"]])
    ws_summary.append(["Лист ожидания (распределение)", stats["totals"]["waitlist"]])
    ws_summary.append(["В вишлисте (ожидание мест)", len(wishlist_items)])
    ws_summary.append([])

    summary_headers = [
        "Электив",
        "Преподаватель",
        "Записано",
        "Вместимость",
        "Свободно",
        "В вишлисте",
    ]
    ws_summary.append(summary_headers)
    for cell in ws_summary[ws_summary.max_row]:
        cell.font = header_font
        cell.fill = header_fill

    for el in stats["electives"]:
        cap = int(el["capacity"])
        taken = int(el.get("assigned_count", len(el.get("students", []))))
        ws_summary.append(
            [
                el["title"],
                el.get("teacher") or "",
                taken,
                cap,
                max(0, cap - taken),
                wishlist_by_elective.get(int(el["id"]), 0),
            ]
        )

    for col in ws_summary.columns:
        max_len = max((len(str(c.value or "")) for c in col), default=10)
        ws_summary.column_dimensions[col[0].column_letter].width = min(max_len + 4, 48)

    used_titles = {"Сводка", "Лист ожидания"}
    for el in stats["electives"]:
        ws = wb.create_sheet(title=_safe_sheet_title(el["title"], used_titles))
        ws.append([el["title"]])
        ws["A1"].font = bold_font
        ws.append(["Преподаватель:", el.get("teacher") or "—"])
        ws.append([])
        ws.append(["№", "ФИО", "Группа", "Поток", "Статус"])
        for cell in ws[ws.max_row]:
            cell.font = header_font
            cell.fill = header_fill
        for idx, student in enumerate(el.get("students", []), start=1):
            ws.append(
                [
                    idx,
                    student["full_name"],
                    student.get("group_code") or student.get("stream_code") or "",
                    student.get("stream_code") or "",
                    "ручное" if student.get("is_manual") else "записан",
                ]
            )
        for col in ws.columns:
            max_len = max((len(str(c.value or "")) for c in col), default=10)
            ws.column_dimensions[col[0].column_letter].width = min(max_len + 4, 48)

    ws_wait = wb.create_sheet(title="Лист ожидания")
    ws_wait.append(["Тип", "ФИО", "Группа", "Поток", "Желаемый электив"])
    for cell in ws_wait[1]:
        cell.font = header_font
        cell.fill = header_fill
    for w in stats.get("waitlist", []):
        ws_wait.append(
            [
                "Не распределён",
                w["full_name"],
                w.get("group_code") or w.get("stream_code") or "",
                w.get("stream_code") or "",
                ", ".join(p["title"] for p in w.get("priorities", [])),
            ]
        )
    for item in wishlist_items:
        ws_wait.append(
            [
                "Вишлист",
                item["full_name"],
                item.get("group_code") or item.get("stream_code") or "",
                item.get("stream_code") or "",
                item.get("elective_title") or "",
            ]
        )
    for col in ws_wait.columns:
        max_len = max((len(str(c.value or "")) for c in col), default=10)
        ws_wait.column_dimensions[col[0].column_letter].width = min(max_len + 4, 48)

    out = io.BytesIO()
    wb.save(out)
    return out.getvalue()


async def build_elective_xlsx(
    db: aiosqlite.Connection, campaign_id: int, elective_id: int
) -> tuple[str, bytes]:
    """Формирует отдельный Excel-файл (.xlsx) по одному элективу с учётом приоритетов вишлиста."""
    import io

    from openpyxl import Workbook
    from openpyxl.styles import Font, PatternFill

    stats = await build_stats(db, campaign_id)
    el = next((e for e in stats["electives"] if int(e["id"]) == int(elective_id)), None)
    if not el:
        raise ValueError("elective_not_found")

    wishlist_items = [
        w for w in await repo.list_wishlist_by_campaign(db, campaign_id)
        if int(w["elective_id"]) == int(elective_id)
    ]
    wishlist_items.sort(key=lambda w: (int(w.get("priority") or 1), int(w.get("created_at") or 0)))

    wb = Workbook()
    ws = wb.active
    ws.title = "Список"

    header_font = Font(bold=True, color="FFFFFF")
    header_fill = PatternFill(start_color="0A2463", end_color="0A2463", fill_type="solid")

    ws.append([el["title"]])
    ws["A1"].font = Font(bold=True)
    ws.append(["Преподаватель:", el.get("teacher") or "—"])
    ws.append(["Кампания:", stats["campaign"]["title"]])
    ws.append([])
    ws.append(["№", "ФИО", "Группа", "Поток", "Статус"])
    for cell in ws[ws.max_row]:
        cell.font = header_font
        cell.fill = header_fill

    for idx, student in enumerate(el.get("students", []), start=1):
        ws.append(
            [
                idx,
                student["full_name"],
                student.get("group_code") or student.get("stream_code") or "",
                student.get("stream_code") or "",
                "ручное" if student.get("is_manual") else "записан",
            ]
        )

    if wishlist_items:
        ws.append([])
        ws.append(["Лист ожидания (по приоритетам)"])
        ws.cell(ws.max_row, 1).font = Font(bold=True)
        ws.append(["Приоритет", "ФИО", "Группа", "Поток"])
        for cell in ws[ws.max_row]:
            cell.font = header_font
            cell.fill = header_fill
        for w in wishlist_items:
            ws.append(
                [
                    int(w.get("priority") or 1),
                    w["full_name"],
                    w.get("group_code") or w.get("stream_code") or "",
                    w.get("stream_code") or "",
                ]
            )

    for col in ws.columns:
        max_len = max((len(str(c.value or "")) for c in col), default=10)
        ws.column_dimensions[col[0].column_letter].width = min(max_len + 4, 48)

    out = io.BytesIO()
    wb.save(out)
    return el["title"], out.getvalue()
