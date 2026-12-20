"""Эталонный список студентов (roster): шаблон Excel, импорт, синхронизация с СДО и поиск не записавшихся."""

from __future__ import annotations

import io
import re

import aiohttp
import aiosqlite
from openpyxl import Workbook, load_workbook
from openpyxl.styles import Font, PatternFill

from app.config import settings
from app.db import repo
from app.services import streams as streams_service
from app.services.common import normalize_name
from app.services.errors import ServiceError

_GROUP_RE = re.compile(r"\b\d{2}-[А-Яа-яA-Za-z]{2,5}бо(?:-\d+[а-я]?)?\b")


def build_template_xlsx() -> bytes:
    """Формирует пример Excel-файла для импорта списка студентов."""
    wb = Workbook()
    ws = wb.active
    ws.title = "Студенты"

    headers = ["ФИО", "Группа", "Логин СДО (необяз.)"]
    ws.append(headers)
    header_font = Font(bold=True, color="FFFFFF")
    header_fill = PatternFill(start_color="0057FF", end_color="0057FF", fill_type="solid")
    for cell in ws[1]:
        cell.font = header_font
        cell.fill = header_fill

    ws.append(["Иванов Иван Иванович", "23-ИСбо-1", "23-isbo-001"])
    ws.append(["Петрова Анна Сергеевна", "24-ИСбо-1", "24-isbo-015"])

    ws.column_dimensions["A"].width = 34
    ws.column_dimensions["B"].width = 18
    ws.column_dimensions["C"].width = 24

    out = io.BytesIO()
    wb.save(out)
    return out.getvalue()


async def _resolve_stream_id(
    streams_by_code: dict[str, int], group_code: str
) -> int | None:
    if not group_code:
        return None
    try:
        base, _ = streams_service.split_group_code(group_code)
    except Exception:
        base = group_code.split("-")[0]
    return streams_by_code.get(base.lower())


async def import_excel_roster(db: aiosqlite.Connection, raw: bytes) -> dict:
    """Импортирует список студентов из .xlsx (поддерживает наш шаблон и выгрузку Moodle)."""
    try:
        wb = load_workbook(io.BytesIO(raw), data_only=True)
    except Exception as exc:
        raise ServiceError(
            "invalid_excel", f"Не удалось прочитать Excel-файл: {exc}", status=400
        ) from exc

    ws = wb.active
    rows = list(ws.iter_rows(values_only=True))
    if not rows:
        return {"imported": 0, "total_roster": len(await repo.list_roster(db))}

    headers = [str(h or "").strip().lower() for h in rows[0]]
    has_header = any(
        k in h
        for h in headers
        for k in ("фио", "имя", "фамил", "name", "student", "групп", "group", "логин", "username")
    )
    data_rows = rows[1:] if has_header else rows

    def _find_idx(*keys: str) -> int | None:
        if not has_header:
            return None
        for idx, h in enumerate(headers):
            if any(k in h for k in keys):
                return idx
        return None

    fio_idx = _find_idx("фио", "full name", "fullname", "студент")
    first_idx = _find_idx("имя", "first name", "firstname")
    last_idx = _find_idx("фамил", "last name", "lastname", "surname")
    group_idx = _find_idx("групп", "group", "когорт", "cohort")
    login_idx = _find_idx("логин", "username", "login", "id пользователя")

    streams_list = await repo.list_streams(db)
    streams_by_code = {s["code"].lower(): int(s["id"]) for s in streams_list}

    entries: list[dict] = []
    for row in data_rows:
        if not row or not any(row):
            continue
        if fio_idx is not None and fio_idx < len(row):
            full_name = str(row[fio_idx] or "").strip()
        elif last_idx is not None and first_idx is not None:
            last = str(row[last_idx] or "").strip() if last_idx < len(row) else ""
            first = str(row[first_idx] or "").strip() if first_idx < len(row) else ""
            full_name = f"{last} {first}".strip()
        else:
            full_name = str(row[0] or "").strip()

        if not full_name:
            continue

        raw_group = (
            str(row[group_idx] or "").strip()
            if group_idx is not None and group_idx < len(row)
            else (str(row[1] or "").strip() if not has_header and len(row) > 1 else "")
        )
        m = _GROUP_RE.search(raw_group)
        group_code = m.group(0) if m else raw_group.split(",")[0].strip()

        moodle_username = (
            str(row[login_idx] or "").strip()
            if login_idx is not None and login_idx < len(row)
            else (str(row[2] or "").strip() if not has_header and len(row) > 2 else "")
        )

        entries.append(
            {
                "stream_id": await _resolve_stream_id(streams_by_code, group_code),
                "group_code": group_code,
                "full_name": full_name,
                "normalized_name": normalize_name(full_name),
                "moodle_username": moodle_username,
                "source": "excel",
            }
        )

    imported = await repo.upsert_roster_entries(db, entries)
    return {
        "imported": imported,
        "total_roster": len(await repo.list_roster(db)),
    }


async def _get_moodle_token(username: str, password: str) -> str:
    """Получает токен Moodle по логину и паролю администратора СДО."""
    url = f"{settings.moodle_url.rstrip('/')}/login/token.php"
    timeout = aiohttp.ClientTimeout(total=settings.moodle_timeout)
    payload = {
        "username": username,
        "password": password,
        "service": settings.moodle_service or "moodle_mobile_app",
    }
    async with aiohttp.ClientSession(timeout=timeout) as session:
        async with session.post(url, data=payload) as resp:
            data = await resp.json(content_type=None)
    if not isinstance(data, dict) or not data.get("token"):
        err = data.get("error") if isinstance(data, dict) else "Неверный ответ СДО"
        raise ServiceError("moodle_auth_failed", f"Ошибка входа в СДО: {err}", status=401)
    return str(data["token"])


async def sync_roster_from_moodle(
    db: aiosqlite.Connection,
    *,
    username: str | None = None,
    password: str | None = None,
    stream_codes: list[str] | None = None,
) -> dict:
    """Синхронизирует глобальные группы (когорты) из СДО Moodle."""
    if username and password:
        token = await _get_moodle_token(username.strip(), password)
    else:
        token = (settings.moodle_admin_token or "").strip()
    if not token:
        raise ServiceError(
            "moodle_token_missing",
            "Укажите логин и пароль администратора СДО (или задайте MOODLE_ADMIN_TOKEN в .env).",
            status=400,
        )

    endpoint = f"{settings.moodle_url.rstrip('/')}/webservice/rest/server.php"
    timeout = aiohttp.ClientTimeout(total=settings.moodle_timeout)

    async def _call(fn: str, **params: str | int) -> object:
        payload = {
            "wstoken": token,
            "wsfunction": fn,
            "moodlewsrestformat": "json",
            **params,
        }
        async with aiohttp.ClientSession(timeout=timeout) as session:
            async with session.post(endpoint, data=payload) as resp:
                data = await resp.json(content_type=None)
        if isinstance(data, dict) and data.get("exception"):
            raise ServiceError(
                "moodle_api_error",
                f"Ошибка Moodle API: {data.get('message') or data.get('exception')}",
                status=502,
            )
        return data

    cohorts = await _call("core_cohort_get_cohorts")
    if not isinstance(cohorts, list):
        raise ServiceError("moodle_api_error", "Неожиданный ответ core_cohort_get_cohorts", 502)

    streams_list = await repo.list_streams(db)
    streams_by_code = {s["code"].lower(): int(s["id"]) for s in streams_list}

    allowed_lower = {c.strip().lower() for c in (stream_codes or []) if c.strip()}
    entries: list[dict] = []
    for cohort in cohorts:
        name = str(cohort.get("name") or "").strip()
        if not _GROUP_RE.search(name):
            continue
        if allowed_lower and not any(code in name.lower() for code in allowed_lower):
            continue
        cid = int(cohort["id"])
        members_res = await _call(
            "core_cohort_get_cohort_members", **{"cohortids[0]": cid}
        )
        user_ids: list[int] = []
        if isinstance(members_res, list) and members_res:
            user_ids = [int(uid) for uid in members_res[0].get("userids", [])]
        if not user_ids:
            continue

        params = {f"values[{i}]": uid for i, uid in enumerate(user_ids)}
        users = await _call("core_user_get_users_by_field", field="id", **params)
        if not isinstance(users, list):
            continue
        stream_id = await _resolve_stream_id(streams_by_code, name)
        for u in users:
            full_name = str(u.get("fullname") or "").strip()
            if not full_name:
                continue
            entries.append(
                {
                    "stream_id": stream_id,
                    "group_code": name,
                    "full_name": full_name,
                    "normalized_name": normalize_name(full_name),
                    "moodle_username": str(u.get("username") or "").strip(),
                    "source": "sdo",
                }
            )

    imported = await repo.upsert_roster_entries(db, entries)
    return {
        "imported": imported,
        "total_roster": len(await repo.list_roster(db)),
    }


async def list_not_enrolled(
    db: aiosqlite.Connection, campaign_id: int, stream_id: int | None = None
) -> dict:
    """Возвращает студентов из эталонного списка, не подавших заявку в кампанию."""
    roster = await repo.list_roster(db)
    if stream_id is not None:
        roster = [p for p in roster if p.get("stream_id") == stream_id]
    async with db.execute(
        """
        SELECT normalized_name, moodle_username, group_code
        FROM submissions
        WHERE campaign_id = ?
        """,
        (campaign_id,),
    ) as cur:
        subs = [dict(r) for r in await cur.fetchall()]

    enrolled_usernames = {
        str(s["moodle_username"]).strip().lower()
        for s in subs
        if s.get("moodle_username")
    }
    enrolled_names = {str(s["normalized_name"]).strip() for s in subs if s.get("normalized_name")}

    missing = []
    for person in roster:
        uname = str(person.get("moodle_username") or "").strip().lower()
        if uname and uname in enrolled_usernames:
            continue
        if person["normalized_name"] in enrolled_names:
            continue
        missing.append(
            {
                "id": int(person["id"]),
                "full_name": person["full_name"],
                "group_code": person["group_code"],
                "stream_code": person.get("stream_code") or "",
                "moodle_username": person.get("moodle_username") or "",
                "source": person.get("source") or "excel",
            }
        )

    return {
        "total_roster": len(roster),
        "missing_count": len(missing),
        "missing": missing,
    }


async def auto_assign_missing(
    db: aiosqlite.Connection, campaign_id: int, stream_id: int | None = None
) -> dict:
    """Распределяет незаписавшихся студентов из roster на свободные места (равномерно)."""
    from app.services import electives as electives_service

    missing_data = await list_not_enrolled(db, campaign_id, stream_id=stream_id)
    missing = missing_data["missing"]
    roster_map = {int(r["id"]): r for r in await repo.list_roster(db)}

    assigned = 0
    skipped = 0
    for person in missing:
        r = roster_map.get(int(person["id"]))
        if not r or not r.get("stream_id"):
            skipped += 1
            continue
        sid = int(r["stream_id"])
        catalog = await electives_service.catalog_for_stream(
            db, sid, campaign_id=campaign_id, campaign_status="open"
        )
        available = [
            e for e in catalog
            if int(e["limit"]) - int(e["enrolled"]) > 0
        ]
        if not available:
            skipped += 1
            continue
        available.sort(key=lambda e: int(e["limit"]) - int(e["enrolled"]), reverse=True)
        chosen = available[0]
        elective_id = int(chosen["id"])

        cur = await db.execute(
            """
            INSERT INTO submissions (
                campaign_id, stream_id, full_name, normalized_name, group_code, moodle_username
            )
            VALUES (?, ?, ?, ?, ?, ?)
            """,
            (
                campaign_id,
                sid,
                r["full_name"],
                r["normalized_name"],
                r.get("group_code") or "",
                r.get("moodle_username") or "",
            ),
        )
        sub_id = int(cur.lastrowid or 0)
        if sub_id:
            await db.execute(
                """
                INSERT INTO priorities (submission_id, elective_id, priority)
                VALUES (?, ?, 1)
                """,
                (sub_id, elective_id),
            )
            assigned += 1
        else:
            skipped += 1

    await db.commit()
    return {"assigned": assigned, "skipped": skipped}
