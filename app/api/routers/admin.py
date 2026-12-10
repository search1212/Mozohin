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
