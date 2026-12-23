"""Публичные страницы и API для студентов."""

from __future__ import annotations

import logging
from typing import Annotated

import aiosqlite
from fastapi import APIRouter, Depends, HTTPException, Request, Response, status
from fastapi.responses import HTMLResponse, JSONResponse

from app.api.deps import get_db
from app.api.schemas import PrioritiesIn, SdoCompleteIn, SdoLoginIn, StudentLoginIn, SubmissionIn
from app.config import settings
from app.db import repo
from app.services import campaigns
from app.services import electives as electives_service
from app.services import streams as streams_service
from app.services import submissions as submissions_service
from app.services.auth import (
    SDO_SESSION_COOKIE,
    STUDENT_COOKIE,
    client_ip,
    cookie_secure,
    is_choice_rate_limited,
    parse_sdo_session,
    parse_sdo_ticket,
    record_choice_action,
    sdo_session_token,
    sdo_ticket_token,
    student_id,
    student_token,
)
from app.services.common import normalize_name
from app.services.errors import ServiceError
from app.services.moodle import authenticate_moodle
from app.templating import templates

log = logging.getLogger(__name__)

router = APIRouter()
Db = Annotated[aiosqlite.Connection, Depends(get_db)]

COOKIE_MAX_AGE = 30 * 86400


async def build_catalog(db: aiosqlite.Connection) -> dict:
    """Каталог для главной: кампания, потоки и элективы с квотами по потокам."""
    campaign = await campaigns.get_current(db)
    streams = await streams_service.list_streams(db, active_only=True)

    campaign_id = int(campaign["id"]) if campaign else None
    campaign_status = str(campaign["status"]) if campaign else None
    live = bool(campaign and campaign_status == "open")
    global_counts: dict[int, int] = {}
    wish_counts: dict[int, int] = {}
    stream_counts: dict[int, dict[int, int]] = {}
    if live and campaign_id is not None:
        global_counts = await repo.choice_counts(db, campaign_id)
        wish_counts = await repo.wishlist_counts(db, campaign_id)
        for stream in streams:
            stream_id = int(stream["id"])
            stream_counts[stream_id] = await repo.choice_counts(
                db, campaign_id, stream_id=stream_id
            )

    merged: dict[int, dict] = {}
    for stream in streams:
        stream_id = int(stream["id"])
        for elective in await electives_service.catalog_for_stream(
            db,
            stream_id,
            campaign_id=campaign_id,
            campaign_status=campaign_status,
        ):
            elective_id = int(elective["id"])
            entry = merged.get(elective_id)
            if entry is None:
                entry = {
                    "id": elective_id,
                    "title": elective["title"],
                    "short_description": elective["short_description"],
                    "description": elective["description"],
                    "teacher": elective["teacher"],
                    "teacher_bio": elective["teacher_bio"],
                    "image_url": elective.get("image_url") or "",
                    "capacity": int(elective["capacity"]),
                    "min_capacity": int(elective["min_capacity"]),
                    "sort_order": int(elective.get("sort_order") or 0),
                    "wishlist_count": wish_counts.get(elective_id, 0),
                    "stream_ids": [],
                    "stream_data": {},
                }
                merged[elective_id] = entry
            entry["stream_ids"].append(stream_id)

            enrolled = int(elective["enrolled"])
            if live:
                if elective["stream_scoped"]:
                    enrolled = stream_counts.get(stream_id, {}).get(elective_id, 0)
                else:
                    enrolled = global_counts.get(elective_id, 0)
            limit = int(elective["limit"])
            entry["stream_data"][str(stream_id)] = {
                "limit": limit,
                "enrolled": enrolled,
                "remaining": max(0, limit - enrolled),
            }

    return {
        "campaign": campaign,
        "auth_mode": "sdo" if settings.moodle_required else "manual",
        "moodle_url": settings.moodle_url,
        "max_choices": settings.max_choices,
        "streams": [
            {key: stream[key] for key in ("id", "code", "title", "course", "label")}
            for stream in streams
        ],
        "electives": sorted(
            merged.values(), key=lambda item: (item["sort_order"], item["id"])
        ),
    }


def _set_student_cookies(
    request: Request,
    response: Response,
    *,
    sdo_student: dict | None = None,
    submission_id: int | None = None,
) -> None:
    secure = cookie_secure(request)
    if sdo_student is not None:
        response.set_cookie(
            SDO_SESSION_COOKIE,
            sdo_session_token(sdo_student),
            max_age=COOKIE_MAX_AGE,
            httponly=True,
            samesite="lax",
            secure=secure,
        )
    if submission_id is not None:
        response.set_cookie(
            STUDENT_COOKIE,
            student_token(submission_id),
            max_age=COOKIE_MAX_AGE,
            httponly=True,
            samesite="lax",
            secure=secure,
        )
    else:
        response.delete_cookie(STUDENT_COOKIE)


@router.get("/", response_class=HTMLResponse)
async def index(request: Request, db: Db) -> Response:
    catalog = await build_catalog(db)
    return templates.TemplateResponse(
        request,
        "index.html",
        {
            "app_title": settings.app_title,
            "catalog": catalog,
            "max_choices": settings.max_choices,
        },
    )


@router.get("/api/catalog")
async def api_catalog(db: Db) -> dict:
    return await build_catalog(db)


@router.post("/api/student/sdo-login")
async def student_sdo_login(
    payload: SdoLoginIn, request: Request, response: Response, db: Db
) -> dict:
    """Авторизация студента через СДО КГУ (Moodle) с извлечением ФИО и группы."""
    streams = await streams_service.list_streams(db, active_only=True)
    profile = await authenticate_moodle(payload.username, payload.password, streams)

    if not profile.matched_stream:
        if profile.raw_group:
            raise ServiceError(
                "sdo_stream_unavailable",
                (
                    f"Ваша группа из СДО ({profile.raw_group}) пока не участвует "
                    "в текущем выборе элективов."
                ),
                status=403,
            )
        if settings.moodle_strict_group:
            raise ServiceError(
                "sdo_group_missing",
                "В вашем профиле СДО не указана учебная группа. Обратитесь в деканат.",
                status=422,
            )
        ticket = sdo_ticket_token(
            {
                "moodle_id": profile.moodle_id,
                "username": profile.username,
                "full_name": profile.full_name,
            }
        )
        return {
            "needs_group": True,
            "full_name": profile.full_name,
            "username": profile.username,
            "sdo_ticket": ticket,
        }

    stream = profile.matched_stream
    student_data = {
        "moodle_id": profile.moodle_id,
        "username": profile.username,
        "full_name": profile.full_name,
        "group_code": profile.display_group or stream["code"],
        "stream_id": int(stream["id"]),
        "course": int(stream["course"]),
    }

    campaign = await campaigns.get_current(db)
    submission = None
    if campaign is not None:
        submission = await submissions_service.find_for_student(
            db,
            campaign_id=int(campaign["id"]),
            stream_id=int(stream["id"]),
            full_name=profile.full_name,
            moodle_user_id=profile.moodle_id or None,
        )

    _set_student_cookies(
        request,
        response,
        sdo_student=student_data,
        submission_id=int(submission["id"]) if submission else None,
    )
    return {
        "needs_group": False,
        "student": student_data,
        "submission": submission,
    }


@router.post("/api/student/sdo-complete")
async def student_sdo_complete(
    payload: SdoCompleteIn, request: Request, response: Response, db: Db
) -> dict:
    """Завершение входа после указания группы, если в профиле СДО группа отсутствовала."""
    ticket_data = parse_sdo_ticket(payload.sdo_ticket)
    if not ticket_data:
        raise ServiceError(
            "sdo_ticket_expired",
            "Время подтверждения истекло — войдите через СДО заново.",
            status=401,
        )

    base, group_num = streams_service.split_group_code(payload.group_code)
    active_streams = await streams_service.list_streams(db, active_only=True)
    stream = next(
        (item for item in active_streams if item["code"].lower() == base.lower()),
        None,
    )
    if not stream:
        raise ServiceError(
            "group_code_invalid",
            "Группа не найдена: проверьте формат, например 24-ИСбо-1",
        )

    display_group = f"{stream['code']}-{group_num}" if group_num else stream["code"]
    moodle_id = int(ticket_data.get("moodle_id") or 0)
    student_data = {
        "moodle_id": moodle_id,
        "username": str(ticket_data.get("username") or ""),
        "full_name": str(ticket_data["full_name"]),
        "group_code": display_group,
        "stream_id": int(stream["id"]),
        "course": int(stream["course"]),
    }

    campaign = await campaigns.get_current(db)
    submission = None
    if campaign is not None:
        submission = await submissions_service.find_for_student(
            db,
            campaign_id=int(campaign["id"]),
            stream_id=int(stream["id"]),
            full_name=student_data["full_name"],
            moodle_user_id=moodle_id or None,
        )

    _set_student_cookies(
        request,
        response,
        sdo_student=student_data,
        submission_id=int(submission["id"]) if submission else None,
    )
    return {
        "student": student_data,
        "submission": submission,
    }


@router.get("/api/student/me", response_model=None)
async def student_me(request: Request, response: Response, db: Db) -> dict | Response:
    """Текущая сессия студента: восстанавливается по СДО-cookie или заявке."""
    campaign = await campaigns.get_current(db)
    closed = campaign is None or campaign["status"] != "open"

    sdo_student = parse_sdo_session(request.cookies.get(SDO_SESSION_COOKIE))
    if sdo_student:
        stream = await repo.get_stream(db, int(sdo_student["stream_id"]))
        if not stream or not stream["is_active"]:
            resp = JSONResponse(status_code=404, content={"detail": "submission_not_found"})
            resp.delete_cookie(SDO_SESSION_COOKIE)
            resp.delete_cookie(STUDENT_COOKIE)
            return resp
        submission = None
        if campaign is not None:
            submission = await submissions_service.find_for_student(
                db,
                campaign_id=int(campaign["id"]),
                stream_id=int(stream["id"]),
                full_name=str(sdo_student["full_name"]),
                moodle_user_id=int(sdo_student["moodle_id"])
                if sdo_student.get("moodle_id")
                else None,
            )
        if submission:
            _set_student_cookies(
                request,
                response,
                submission_id=int(submission["id"]),
            )
        else:
            response.delete_cookie(STUDENT_COOKIE)
        return {
            "student": sdo_student,
            "submission": submission,
            "campaign_closed": closed,
        }

    if settings.moodle_required:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="submission_not_found")

    sub_id = student_id(request.cookies.get(STUDENT_COOKIE))
    if not sub_id:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="submission_not_found")
    submission = await submissions_service.get_for_student(db, sub_id)
    if not submission:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="submission_not_found")
    if campaign is not None and int(submission["campaign_id"]) != int(campaign["id"]):
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="submission_not_found")

    student_data = {
        "moodle_id": 0,
        "username": "",
        "full_name": submission["full_name"],
        "group_code": submission["group_code"],
        "stream_id": int(submission["stream"]["id"]),
        "course": submission["stream"]["course"],
    }
    return {
        "student": student_data,
        "submission": submission,
        "campaign_closed": closed,
    }


@router.post("/api/student/login")
async def student_login(
    payload: StudentLoginIn, request: Request, response: Response, db: Db
) -> dict:
    """Ручной вход по ФИО и группе (работает только когда MOODLE_REQUIRED=false)."""
    if settings.moodle_required:
        raise ServiceError(
            "sdo_auth_required",
            "Вход выполняется через учётную запись СДО КГУ",
            status=401,
        )
    submission = await submissions_service.login(
        db, full_name=payload.full_name, group_code=payload.group_code
    )
    if submission:
        response.set_cookie(
            STUDENT_COOKIE,
            student_token(submission["id"]),
            max_age=COOKIE_MAX_AGE,
            httponly=True,
            samesite="lax",
            secure=cookie_secure(request),
        )
    else:
        response.delete_cookie(STUDENT_COOKIE)
    return {"submission": submission}


@router.post("/api/student/test-login")
async def student_test_login(request: Request, response: Response, db: Db) -> dict:
    """Вход под тестовым студентом в поток 23 (например, 23-ИСбо-1)."""
    streams = await streams_service.list_streams(db, active_only=True)
    stream = next((s for s in streams if str(s["code"]).startswith("23-")), None)
    if not stream and streams:
        stream = streams[0]
    if not stream:
        raise ServiceError("stream_not_found", "Нет доступных потоков", status=404)

    group_code = f"{stream['code']}-1"
    student_payload = {
        "moodle_id": 999999,
        "username": "test-user-23",
        "full_name": "Тестовый Студент",
        "stream_id": int(stream["id"]),
        "stream_code": stream["code"],
        "group_code": group_code,
        "course": stream.get("course") or 4,
    }
    response.set_cookie(
        SDO_SESSION_COOKIE,
        sdo_session_token(student_payload),
        max_age=COOKIE_MAX_AGE,
        httponly=True,
        samesite="lax",
        secure=cookie_secure(request),
    )
    campaign = await campaigns.get_current(db)
    sub_data = None
    if campaign:
        existing = await repo.find_submission(
            db,
            campaign_id=int(campaign["id"]),
            stream_id=int(stream["id"]),
            normalized_name=normalize_name(student_payload["full_name"]),
        )
        if existing:
            sub_data = await submissions_service.get_for_student(db, int(existing["id"]))
            if sub_data:
                response.set_cookie(
                    STUDENT_COOKIE,
                    student_token(sub_data["id"]),
                    max_age=COOKIE_MAX_AGE,
                    httponly=True,
                    samesite="lax",
                    secure=cookie_secure(request),
                )
    return {"student": student_payload, "submission": sub_data}


@router.post("/api/student/logout")
async def student_logout(response: Response) -> dict:
    response.delete_cookie(STUDENT_COOKIE)
    response.delete_cookie(SDO_SESSION_COOKIE)
    return {"ok": True}


def _check_choice_rate_limit(request: Request) -> None:
    ip = client_ip(request)
    if is_choice_rate_limited(ip):
        raise ServiceError(
            "rate_limited",
            "Слишком частая смена выбора. Подождите минуту и попробуйте снова.",
            status=429,
        )
    record_choice_action(ip)


@router.post("/api/submissions")
async def create_submission(
    payload: SubmissionIn, request: Request, response: Response, db: Db
) -> dict:
    _check_choice_rate_limit(request)
    sdo_student = parse_sdo_session(request.cookies.get(SDO_SESSION_COOKIE))
    if settings.moodle_required and not sdo_student:
        raise ServiceError(
            "sdo_auth_required",
            "Для выбора электива войдите через СДО КГУ",
            status=401,
        )

    if sdo_student:
        stream_id = int(sdo_student["stream_id"])
        full_name = str(sdo_student["full_name"])
        group_code = str(sdo_student.get("group_code") or "")
        course = None
        moodle_user_id = int(sdo_student["moodle_id"]) if sdo_student.get("moodle_id") else None
        moodle_username = str(sdo_student.get("username") or "")
    else:
        stream_id = payload.stream_id
        full_name = payload.full_name
        group_code = payload.group_code
        course = payload.course
        moodle_user_id = None
        moodle_username = ""

    submission, created = await submissions_service.submit(
        db,
        stream_id=stream_id,
        full_name=full_name,
        elective_ids=payload.elective_ids(),
        course=course,
        group_code=group_code,
        moodle_user_id=moodle_user_id,
        moodle_username=moodle_username,
    )
    response.set_cookie(
        STUDENT_COOKIE,
        student_token(submission["id"]),
        max_age=COOKIE_MAX_AGE,
        httponly=True,
        samesite="lax",
        secure=cookie_secure(request),
    )
    response.status_code = status.HTTP_201_CREATED if created else status.HTTP_200_OK
    return {"submission": submission}


@router.get("/api/submissions/me", response_model=None)
async def my_submission(request: Request, response: Response, db: Db) -> dict | Response:
    submission_id = student_id(request.cookies.get(STUDENT_COOKIE))
    if not submission_id:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="submission_not_found")

    submission = await submissions_service.get_for_student(db, submission_id)
    if not submission:
        resp = JSONResponse(status_code=404, content={"detail": "submission_not_found"})
        resp.delete_cookie(STUDENT_COOKIE)
        return resp

    campaign = await campaigns.get_current(db)
    if campaign is not None and int(submission["campaign_id"]) != int(campaign["id"]):
        existing = await repo.find_submission(
            db,
            campaign_id=int(campaign["id"]),
            stream_id=int(submission["stream"]["id"]),
            normalized_name=normalize_name(submission["full_name"]),
        )
        if not existing:
            resp = JSONResponse(status_code=404, content={"detail": "submission_not_found"})
            resp.delete_cookie(STUDENT_COOKIE)
            return resp
        rebound = await submissions_service.get_for_student(db, int(existing["id"]))
        if not rebound:
            resp = JSONResponse(status_code=404, content={"detail": "submission_not_found"})
            resp.delete_cookie(STUDENT_COOKIE)
            return resp
        submission = rebound
        response.set_cookie(
            STUDENT_COOKIE,
            student_token(submission["id"]),
            max_age=COOKIE_MAX_AGE,
            httponly=True,
            samesite="lax",
            secure=cookie_secure(request),
        )

    closed = campaign is None or campaign["status"] != "open"
    if closed:
        response.status_code = status.HTTP_409_CONFLICT
    return {"submission": submission, "campaign_closed": closed}


@router.put("/api/submissions/me")
async def update_my_submission(payload: PrioritiesIn, request: Request, db: Db) -> dict:
    _check_choice_rate_limit(request)
    if settings.moodle_required and not parse_sdo_session(request.cookies.get(SDO_SESSION_COOKIE)):
        raise ServiceError(
            "sdo_auth_required",
            "Для изменения выбора войдите через СДО КГУ",
            status=401,
        )
    submission_id = student_id(request.cookies.get(STUDENT_COOKIE))
    if not submission_id:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="submission_not_found")
    submission = await submissions_service.update_priorities(
        db, submission_id, payload.elective_ids()
    )
    return {"submission": submission}


@router.get("/api/result/me")
async def my_result(request: Request, db: Db) -> dict:
    submission_id = student_id(request.cookies.get(STUDENT_COOKIE))
    if not submission_id:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="result_not_found")
    submission = await repo.get_submission(db, submission_id)
    if not submission:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="result_not_found")
    campaign = await campaigns.get_current(db)
    if campaign is not None and int(submission["campaign_id"]) != int(campaign["id"]):
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="result_not_found")
    result = await submissions_service.student_result(db, submission_id)
    if not result:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="result_not_found")
    return {
        "result": result,
        "submission": {
            "full_name": submission["full_name"],
            "stream_code": submission["stream_code"],
        },
    }


@router.delete("/api/submissions/me")
async def cancel_my_submission(request: Request, response: Response, db: Db) -> dict:
    _check_choice_rate_limit(request)
    if settings.moodle_required and not parse_sdo_session(request.cookies.get(SDO_SESSION_COOKIE)):
        raise ServiceError(
            "sdo_auth_required",
            "Для отмены записи войдите через СДО КГУ",
            status=401,
        )
    submission_id = student_id(request.cookies.get(STUDENT_COOKIE))
    if not submission_id:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="submission_not_found")
    await submissions_service.cancel_submission(db, submission_id)
    response.delete_cookie(STUDENT_COOKIE)
    return {"ok": True}


async def _wishlist_identity(
    request: Request, db: aiosqlite.Connection
) -> tuple[int, int, str, str, str]:
    """Возвращает (campaign_id, stream_id, full_name, normalized_name, group_code) для вишлиста."""
    campaign = await campaigns.get_current(db)
    if not campaign or campaign["status"] != "open":
        raise ServiceError("campaign_closed", "Кампания выбора закрыта", status=409)
    campaign_id = int(campaign["id"])

    sdo_student = parse_sdo_session(request.cookies.get(SDO_SESSION_COOKIE))
    if sdo_student:
        full_name = str(sdo_student["full_name"])
        return (
            campaign_id,
            int(sdo_student["stream_id"]),
            full_name,
            normalize_name(full_name),
            str(sdo_student.get("group_code") or ""),
        )

    submission_id = student_id(request.cookies.get(STUDENT_COOKIE))
    if submission_id:
        sub = await repo.get_submission(db, submission_id)
        if sub and int(sub["campaign_id"]) == campaign_id:
            full_name = str(sub["full_name"])
            return (
                campaign_id,
                int(sub["stream_id"]),
                full_name,
                normalize_name(full_name),
                str(sub.get("group_code") or sub["stream_code"]),
            )

    raise ServiceError(
        "auth_required",
        "Сначала войдите (введите ФИО и группу или войдите через СДО)",
        status=401,
    )


@router.get("/api/wishlist/me")
async def my_wishlist(request: Request, db: Db) -> dict:
    try:
        campaign_id, stream_id, _, normalized_name, _ = await _wishlist_identity(request, db)
    except ServiceError:
        return {"items": []}
    items = await repo.list_wishlist_for_student(
        db,
        campaign_id=campaign_id,
        stream_id=stream_id,
        normalized_name=normalized_name,
    )
    return {"items": items}


@router.post("/api/wishlist/{elective_id}")
async def add_to_wishlist(
    elective_id: int, request: Request, db: Db, priority: int = 1
) -> dict:
    _check_choice_rate_limit(request)
    campaign_id, stream_id, full_name, normalized_name, group_code = await _wishlist_identity(
        request, db
    )
    try:
        body = await request.json()
        if isinstance(body, dict) and body.get("priority") is not None:
            priority = int(body["priority"])
    except Exception:
        pass
    item = await repo.add_wishlist_item(
        db,
        campaign_id=campaign_id,
        stream_id=stream_id,
        full_name=full_name,
        normalized_name=normalized_name,
        group_code=group_code,
        elective_id=elective_id,
        priority=1 if priority <= 1 else 2,
    )
    return {"item": item}


@router.delete("/api/wishlist/{elective_id}")
async def remove_from_wishlist(elective_id: int, request: Request, db: Db) -> dict:
    _check_choice_rate_limit(request)
    campaign_id, stream_id, _, normalized_name, _ = await _wishlist_identity(request, db)
    removed = await repo.remove_wishlist_item(
        db,
        campaign_id=campaign_id,
        stream_id=stream_id,
        normalized_name=normalized_name,
        elective_id=elective_id,
    )
    return {"ok": removed}
