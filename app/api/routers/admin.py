"""Админские страницы и API."""

from __future__ import annotations

import logging
import secrets
from pathlib import Path
from typing import Annotated

import aiosqlite
from fastapi import APIRouter, Depends, File, HTTPException, Request, Response, UploadFile, status
from fastapi.responses import HTMLResponse, RedirectResponse

from app.api.deps import get_db, require_admin
from app.api.schemas import (
    AssignmentIn,
    CampaignIn,
    CampaignPatch,
    ElectiveIn,
    ImportPreviewIn,
    ImportSaveIn,
    LoginIn,
    StreamIn,
    StreamPatch,
)
from app.config import settings
from app.db import repo
from app.services import campaigns, importer
from app.services import electives as electives_service
from app.services import roster as roster_service
from app.services import stats as stats_service
from app.services import streams as streams_service
from app.services.auth import (
    ADMIN_COOKIE,
    admin_token,
    check_password,
    clear_login_failures,
    client_ip,
    cookie_secure,
    is_admin,
    is_login_rate_limited,
    record_login_failure,
)
from app.templating import STATIC_DIR, templates

log = logging.getLogger(__name__)

router = APIRouter()
Db = Annotated[aiosqlite.Connection, Depends(get_db)]
Admin = Annotated[None, Depends(require_admin)]

SESSION_MAX_AGE = 12 * 3600
MAX_UPLOAD_BYTES = 5 * 1024 * 1024
ALLOWED_IMAGE_SUFFIXES = {".png", ".jpg", ".jpeg", ".webp", ".svg", ".gif"}


@router.get("/admin/electives/new", response_class=HTMLResponse)
async def admin_elective_new(request: Request, db: Db, _: Admin) -> Response:
    streams = await streams_service.list_streams(db)
    return templates.TemplateResponse(
        request,
        "admin_elective_form.html",
        {
            "app_title": settings.app_title,
            "elective": None,
            "streams": streams,
            "default_capacity": settings.default_capacity,
            "default_min_capacity": settings.default_min_capacity,
        },
    )


@router.get("/admin/electives/{elective_id}/edit", response_class=HTMLResponse)
async def admin_elective_edit(elective_id: int, request: Request, db: Db, _: Admin) -> Response:
    elective = next(
        (e for e in await repo.list_electives(db) if int(e["id"]) == elective_id),
        None,
    )
    if not elective:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="elective_not_found")
    streams = await streams_service.list_streams(db)
    return templates.TemplateResponse(
        request,
        "admin_elective_form.html",
        {
            "app_title": settings.app_title,
            "elective": elective,
            "streams": streams,
            "default_capacity": settings.default_capacity,
            "default_min_capacity": settings.default_min_capacity,
        },
    )


@router.get("/admin/login", response_class=HTMLResponse)
async def login_page(request: Request) -> Response:
    if is_admin(request.cookies.get(ADMIN_COOKIE)):
        return RedirectResponse("/admin", status_code=status.HTTP_302_FOUND)
    return templates.TemplateResponse(
        request, "admin_login.html", {"app_title": settings.app_title}
    )


@router.post("/api/admin/login")
async def login(payload: LoginIn, request: Request, response: Response) -> dict:
    ip = client_ip(request)
    if is_login_rate_limited(ip):
        raise HTTPException(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            detail="rate_limited",
        )
    if not check_password(payload.password):
        record_login_failure(ip)
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="invalid_password")
    clear_login_failures(ip)
    response.set_cookie(
        ADMIN_COOKIE,
        admin_token(),
        max_age=SESSION_MAX_AGE,
        httponly=True,
        samesite="lax",
        secure=cookie_secure(request),
    )
    return {"ok": True}


@router.post("/api/admin/logout")
async def logout(response: Response) -> dict:
    response.delete_cookie(ADMIN_COOKIE)
    return {"ok": True}


@router.get("/admin", response_class=HTMLResponse)
async def admin_page(request: Request, db: Db) -> Response:
    if not is_admin(request.cookies.get(ADMIN_COOKIE)):
        return RedirectResponse("/admin/login", status_code=status.HTTP_302_FOUND)
    state = await build_state(db)
    return templates.TemplateResponse(
        request,
        "admin.html",
        {
            "app_title": settings.app_title,
            "state": state,
            "default_capacity": settings.default_capacity,
            "default_min_capacity": settings.default_min_capacity,
        },
    )


async def build_state(db: aiosqlite.Connection, campaign_id: int | None = None) -> dict:
    current = await campaigns.get_current(db)
    all_campaigns = [
        campaigns.serialize_campaign(item) for item in await repo.list_campaigns(db)
    ]
    selected = None
    if campaign_id is not None:
        selected = next(
            (item for item in all_campaigns if int(item["id"]) == campaign_id), None
        )
    if selected is None:
        selected = current
    target_id = int(selected["id"]) if selected else None
    target_status = str(selected["status"]) if selected else None
    return {
        "current": current,
        "selected": selected,
        "default_capacity": settings.default_capacity,
        "default_min_capacity": settings.default_min_capacity,
        "campaigns": all_campaigns,
        "streams": await streams_service.list_streams(db),
        "electives": await electives_service.serialize_for_admin(
            db, campaign_id=target_id, campaign_status=target_status
        ),
    }


@router.get("/api/admin/state")
async def api_state(db: Db, _: Admin, campaign_id: int | None = None) -> dict:
    return await build_state(db, campaign_id=campaign_id)


# --------------------------------------------------------------------------- кампании


@router.post("/api/admin/campaigns")
async def create_campaign(payload: CampaignIn, db: Db, _: Admin) -> dict:
    return await campaigns.create_campaign(db, payload.model_dump())


@router.patch("/api/admin/campaigns/{campaign_id}")
async def update_campaign(campaign_id: int, payload: CampaignPatch, db: Db, _: Admin) -> dict:
    return await campaigns.update_campaign(
        db, campaign_id, payload.model_dump(exclude_unset=True)
    )


@router.delete("/api/admin/campaigns/{campaign_id}")
async def delete_campaign(campaign_id: int, db: Db, _: Admin) -> dict:
    await campaigns.delete_campaign(db, campaign_id)
    return {"ok": True}


@router.post("/api/admin/campaigns/{campaign_id}/open")
async def open_campaign(campaign_id: int, db: Db, _: Admin) -> dict:
    return await campaigns.open_campaign(db, campaign_id)


@router.post("/api/admin/campaigns/{campaign_id}/close")
async def close_campaign(campaign_id: int, db: Db, _: Admin) -> dict:
    return await campaigns.close_campaign(db, campaign_id)


# --------------------------------------------------------------------------- потоки


@router.get("/api/admin/streams")
async def list_streams(db: Db, _: Admin) -> dict:
    return {"streams": await streams_service.list_streams(db)}


@router.post("/api/admin/streams")
async def create_stream(payload: StreamIn, db: Db, _: Admin) -> dict:
    return await streams_service.create_stream(db, payload.model_dump())


@router.patch("/api/admin/streams/{stream_id}")
async def update_stream(stream_id: int, payload: StreamPatch, db: Db, _: Admin) -> dict:
    return await streams_service.update_stream(
        db, stream_id, payload.model_dump(exclude_unset=True)
    )


@router.delete("/api/admin/streams/{stream_id}")
async def delete_stream(stream_id: int, db: Db, _: Admin) -> dict:
    await streams_service.delete_stream(db, stream_id)
    return {"ok": True}


# --------------------------------------------------------------------------- элективы


@router.get("/api/admin/electives")
async def list_electives(db: Db, _: Admin, campaign_id: int | None = None) -> dict:
    return {
        "electives": await electives_service.serialize_for_admin(
            db, campaign_id=campaign_id
        )
    }


@router.post("/api/admin/electives")
async def create_elective(payload: ElectiveIn, db: Db, _: Admin) -> dict:
    data = payload.as_payload()
    elective = await electives_service.create_elective(db, data)
    return {"elective": elective}


@router.patch("/api/admin/electives/{elective_id}")
async def update_elective(elective_id: int, payload: ElectiveIn, db: Db, _: Admin) -> dict:
    elective = await electives_service.update_elective(
        db, elective_id, payload.model_dump(exclude_unset=True)
    )
    return {"elective": elective}


@router.delete("/api/admin/electives/{elective_id}")
async def delete_elective(elective_id: int, db: Db, _: Admin) -> dict:
    await electives_service.delete_elective(db, elective_id)
    return {"ok": True}


@router.post("/api/admin/electives/{elective_id}/streams")
async def set_elective_streams(elective_id: int, payload: dict, db: Db, _: Admin) -> dict:
    links = electives_service.normalize_links(payload.get("links") or [])
    elective = await repo.get_elective(db, elective_id)
    if not elective:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="elective_not_found")
    await repo.set_elective_streams(db, elective_id, links)
    return {"elective": await repo.get_elective(db, elective_id)}


@router.post("/api/admin/upload-image")
async def upload_image(_: Admin, file: UploadFile = File(...)) -> dict:  # noqa: B008
    suffix = Path(file.filename or "").suffix.lower()
    if suffix not in ALLOWED_IMAGE_SUFFIXES:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="image_format_invalid",
        )
    content = await file.read(MAX_UPLOAD_BYTES + 1)
    if not content:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="image_empty",
        )
    if len(content) > MAX_UPLOAD_BYTES:
        raise HTTPException(
            status_code=status.HTTP_413_REQUEST_ENTITY_TOO_LARGE,
            detail="image_too_large",
        )
    if suffix == ".svg" and b"<script" in content.lower():
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="image_format_invalid",
        )
    upload_dir = STATIC_DIR / "img" / "uploads"
    upload_dir.mkdir(parents=True, exist_ok=True)
    name = f"{secrets.token_hex(10)}{suffix}"
    (upload_dir / name).write_bytes(content)
    return {"url": f"/static/img/uploads/{name}"}


# --------------------------------------------------------------------------- импорт


@router.post("/api/admin/import/preview")
async def import_preview(payload: ImportPreviewIn, db: Db, _: Admin) -> dict:
    return await importer.preview_and_store(db, payload.text)


@router.post("/api/admin/import/excel")
async def import_excel(
    db: Db, _: Admin, file: Annotated[UploadFile, File()]
) -> dict:
    import io

    from openpyxl import load_workbook

    filename = (file.filename or "").lower()
    if not filename.endswith(".xlsx"):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Поддерживаются только файлы .xlsx",
        )
    raw = await file.read()
    if len(raw) > 5 * 1024 * 1024:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Файл слишком большой (максимум 5 МБ)",
        )
    try:
        wb = load_workbook(io.BytesIO(raw), data_only=True)
    except Exception as exc:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"Не удалось прочитать Excel-файл: {exc}",
        ) from exc

    ws = wb.active
    rows = list(ws.iter_rows(values_only=True))
    if not rows:
        return {"items": [], "batch_id": 0}

    headers = [str(h or "").strip().lower() for h in rows[0]]
    has_header = any(
        k in h for h in headers for k in ("назван", "title", "курс", "электив", "преподав")
    )
    data_rows = rows[1:] if has_header else rows

    def _col(row: tuple, names: tuple[str, ...], fallback_idx: int) -> str:
        if has_header:
            for idx, h in enumerate(headers):
                if any(n in h for n in names) and idx < len(row):
                    return str(row[idx] or "").strip()
        if fallback_idx < len(row):
            return str(row[fallback_idx] or "").strip()
        return ""

    def _int_col(row: tuple, names: tuple[str, ...], fallback_idx: int, default: int) -> int:
        val = _col(row, names, fallback_idx)
        try:
            return int(float(val)) if val else default
        except ValueError:
            return default

    items: list[dict] = []
    for row in data_rows:
        if not row or not any(row):
            continue
        title = _col(row, ("назван", "title", "курс", "электив"), 0)
        if not title:
            continue
        teacher = _col(row, ("преподав", "teacher", "лектор"), 1)
        short_desc = _col(row, ("кратк", "short"), 2)
        desc = _col(row, ("описан", "desc", "программ"), 3) or short_desc
        capacity = _int_col(
            row, ("вместим", "квот", "мест", "capacity"), 4, settings.default_capacity
        )
        min_cap = _int_col(row, ("мин", "min"), 5, settings.default_min_capacity)
        items.append(
            {
                "title": title,
                "teacher": teacher,
                "short_description": short_desc or desc[:220],
                "description": desc,
                "teacher_bio": "",
                "capacity": max(1, capacity),
                "min_capacity": max(0, min_cap),
            }
        )

    batch_id = await repo.save_import_batch(
        db,
        source_text=f"excel:{file.filename or 'upload.xlsx'}",
        model="excel",
        raw_response="",
    )
    return {"items": items, "batch_id": batch_id}


@router.post("/api/admin/import/save")
async def import_save(payload: ImportSaveIn, db: Db, _: Admin) -> dict:
    return await importer.save_items(
        db,
        items=payload.items,
        stream_ids=payload.stream_ids,
        batch_id=payload.batch_id,
    )


# --------------------------------------------------------------------------- результаты


@router.get("/api/admin/stats")
async def get_stats(db: Db, _: Admin, campaign_id: int | None = None) -> dict:
    current = await campaigns.get_current(db)
    target = campaign_id or (int(current["id"]) if current else 0)
    if not target:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="campaign_not_found")
    return await stats_service.build_stats(db, target)


@router.get("/api/admin/stats.csv")
async def download_stats(campaign_id: int, db: Db, _: Admin) -> Response:
    content = await stats_service.build_csv(db, campaign_id)
    return Response(
        content="\ufeff" + content,
        media_type="text/csv; charset=utf-8",
        headers={"Content-Disposition": f'attachment; filename="electives-{campaign_id}.csv"'},
    )


@router.get("/api/admin/stats.xlsx")
async def download_stats_xlsx(campaign_id: int, db: Db, _: Admin) -> Response:
    content = await stats_service.build_xlsx(db, campaign_id)
    return Response(
        content=content,
        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        headers={"Content-Disposition": f'attachment; filename="electives-{campaign_id}.xlsx"'},
    )


@router.get("/api/admin/roster/template.xlsx")
async def download_roster_template(_: Admin) -> Response:
    content = roster_service.build_template_xlsx()
    return Response(
        content=content,
        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        headers={"Content-Disposition": 'attachment; filename="roster-template.xlsx"'},
    )


@router.post("/api/admin/roster/import")
async def import_roster_excel(
    db: Db, _: Admin, file: Annotated[UploadFile, File()]
) -> dict:
    filename = (file.filename or "").lower()
    if not filename.endswith(".xlsx"):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Поддерживаются только файлы .xlsx",
        )
    raw = await file.read()
    if len(raw) > 5 * 1024 * 1024:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Файл слишком большой (максимум 5 МБ)",
        )
    return await roster_service.import_excel_roster(db, raw)


@router.post("/api/admin/roster/sync-sdo")
async def sync_roster_sdo(request: Request, db: Db, _: Admin) -> dict:
    try:
        body = await request.json()
    except Exception:
        body = {}
    username = body.get("username") if isinstance(body, dict) else None
    password = body.get("password") if isinstance(body, dict) else None
    stream_codes = body.get("stream_codes") if isinstance(body, dict) else None
    return await roster_service.sync_roster_from_moodle(
        db, username=username, password=password, stream_codes=stream_codes
    )


@router.get("/api/admin/roster/missing")
async def get_missing_students(
    db: Db, _: Admin, campaign_id: int | None = None, stream_id: int | None = None
) -> dict:
    current = await campaigns.get_current(db)
    target = campaign_id or (int(current["id"]) if current else 0)
    if not target:
        return {"total_roster": 0, "missing_count": 0, "missing": []}
    return await roster_service.list_not_enrolled(db, target, stream_id=stream_id)


@router.get("/api/admin/electives/{elective_id}/export.xlsx")
async def download_elective_xlsx(
    elective_id: int, db: Db, _: Admin, campaign_id: int | None = None
) -> Response:
    current = await campaigns.get_current(db)
    target = campaign_id or (int(current["id"]) if current else 0)
    if not target:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="campaign_not_found")
    try:
        _, content = await stats_service.build_elective_xlsx(db, target, elective_id)
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc
    return Response(
        content=content,
        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        headers={
            "Content-Disposition": f'attachment; filename="elective-{elective_id}.xlsx"'
        },
    )


@router.post("/api/admin/roster/auto-assign")
async def auto_assign_missing_students(
    request: Request, db: Db, _: Admin
) -> dict:
    try:
        body = await request.json()
    except Exception:
        body = {}
    campaign_id = body.get("campaign_id") if isinstance(body, dict) else None
    stream_id = body.get("stream_id") if isinstance(body, dict) else None
    current = await campaigns.get_current(db)
    target = int(campaign_id) if campaign_id else (int(current["id"]) if current else 0)
    if not target:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="campaign_not_found")
    return await roster_service.auto_assign_missing(
        db, target, stream_id=int(stream_id) if stream_id else None
    )


@router.post("/api/admin/assignments")
async def manual_assignment(payload: AssignmentIn, db: Db, _: Admin) -> dict:
    submission = await repo.get_submission(db, payload.submission_id)
    if not submission:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="submission_not_found")

    campaign = await repo.get_campaign(db, int(submission["campaign_id"]))
    if not campaign or campaign["status"] != "closed":
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="campaign_open")

    if payload.elective_id is None:
        await repo.upsert_assignment(
            db,
            campaign_id=int(campaign["id"]),
            submission_id=payload.submission_id,
            elective_id=None,
            priority=None,
            status="waitlist",
            is_manual=True,
        )
        return {"ok": True}

    elective = await repo.get_elective(db, payload.elective_id)
    if not elective:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="elective_not_found")

    capacity = await repo.capacity_info(db, payload.elective_id, int(submission["stream_id"]))
    if not capacity:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="elective_unavailable")
    limit, stream_scoped = capacity
    enrolled = await repo.enrolled_for(
        db,
        int(campaign["id"]),
        payload.elective_id,
        stream_id=int(submission["stream_id"]) if stream_scoped else None,
    )
    current = await repo.get_assignment(db, payload.submission_id)
    already_here = current is not None and current["elective_id"] == payload.elective_id
    if enrolled >= limit and not already_here:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="capacity_full")

    priority = None
    for row in await repo.get_priorities(db, payload.submission_id):
        if int(row["elective_id"]) == payload.elective_id:
            priority = int(row["priority"])
            break

    await repo.upsert_assignment(
        db,
        campaign_id=int(campaign["id"]),
        submission_id=payload.submission_id,
        elective_id=payload.elective_id,
        priority=priority,
        status="assigned",
        is_manual=True,
    )
    log.info(
        "ручное назначение: заявка %s -> электив %s", payload.submission_id, payload.elective_id
    )
    return {"ok": True}
