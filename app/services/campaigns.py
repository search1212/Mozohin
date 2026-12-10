"""Кампании выбора: открытие, закрытие, автозакрытие по сроку."""

from __future__ import annotations

import logging

import aiosqlite

from app.db import repo
from app.services.distribution import run_distribution
from app.services.errors import ServiceError

log = logging.getLogger(__name__)

STATUS_LABELS = {"draft": "черновик", "open": "идёт выбор", "closed": "закрыта"}


def serialize_campaign(campaign: dict, *, now_ts: int | None = None) -> dict:
    data = dict(campaign)
    data["status_label"] = STATUS_LABELS.get(campaign["status"], campaign["status"])
    current = now_ts or repo.now()
    closes_at = int(campaign["closes_at"])
    data["seconds_left"] = max(0, closes_at - current) if campaign["status"] == "open" else 0
    data["submissions"] = int(campaign.get("submissions", 0))
    return data


async def get_current(db: aiosqlite.Connection) -> dict | None:
    """Текущая кампания для студентов: открытая, иначе последняя созданная.

    Открытая кампания важнее более новой черновой: создание черновика не должно
    скрывать от студентов идущий приём выбора. Все просроченные открытые
    кампании закрываются атомарно.
    """
    campaigns = await repo.list_campaigns(db)
    if not campaigns:
        return None

    now_ts = repo.now()
    closed_something = False
    for campaign in campaigns:
        if campaign["status"] == "open" and now_ts >= int(campaign["closes_at"]):
            if await repo.close_campaign_atomic(db, int(campaign["id"]), now_ts):
                log.info("кампания %s закрыта автоматически по сроку", campaign["id"])
                await run_distribution(db, int(campaign["id"]))
            closed_something = True
    if closed_something:
        campaigns = await repo.list_campaigns(db)

    current = next(
        (campaign for campaign in campaigns if campaign["status"] == "open"),
        campaigns[0],
    )
    current["submissions"] = await repo.campaign_submissions_count(db, int(current["id"]))
    return serialize_campaign(current)


def _parse_dates(payload: dict, campaign: dict | None = None) -> tuple[int, int]:
    base = campaign or {}
    try:
        raw_opens = payload.get("opens_at", base.get("opens_at"))
        opens_at = int(raw_opens) if raw_opens else repo.now()
        raw_closes = payload.get("closes_at", base.get("closes_at"))
        closes_at = int(raw_closes or 0)
    except (TypeError, ValueError) as exc:
        raise ServiceError("campaign_dates_invalid", "Даты кампании некорректны") from exc
    if closes_at <= opens_at:
        raise ServiceError("campaign_dates_invalid", "Дата закрытия должна быть позже открытия")
    return opens_at, closes_at


def _validate_title(title: str) -> str:
    clean = (title or "").strip()
    if len(clean) < 3:
        raise ServiceError("campaign_title_invalid", "Название кампании: минимум 3 символа")
    if len(clean) > 200:
        raise ServiceError("campaign_title_invalid", "Название кампании: не больше 200 символов")
    return clean


async def create_campaign(db: aiosqlite.Connection, payload: dict) -> dict:
    title = _validate_title(payload.get("title") or "")
    opens_at, closes_at = _parse_dates(payload)
    if closes_at <= repo.now():
        raise ServiceError("campaign_dates_invalid", "Дата закрытия должна быть в будущем")
    campaign_id = await repo.create_campaign(
        db, title=title, opens_at=opens_at, closes_at=closes_at, status="draft"
    )
    campaign = await repo.get_campaign(db, campaign_id)
    if campaign:
        campaign["submissions"] = 0
    return serialize_campaign(campaign or {})


async def update_campaign(
    db: aiosqlite.Connection, campaign_id: int, payload: dict
) -> dict:
    campaign = await repo.get_campaign(db, campaign_id)
    if not campaign:
        raise ServiceError("campaign_not_found", "Кампания не найдена", status=404)

    title = _validate_title(payload.get("title", campaign["title"]))
    opens_at, closes_at = _parse_dates(payload, campaign)
    if campaign["status"] == "open" and closes_at <= repo.now():
        raise ServiceError(
            "campaign_dates_invalid",
            "Для открытой кампании дата закрытия должна быть в будущем",
        )

    await repo.update_campaign(
        db, campaign_id, title=title, opens_at=opens_at, closes_at=closes_at
    )
    updated = await repo.get_campaign(db, campaign_id)
    if updated:
        updated["submissions"] = await repo.campaign_submissions_count(db, campaign_id)
    return serialize_campaign(updated or {})


async def delete_campaign(db: aiosqlite.Connection, campaign_id: int) -> None:
    campaign = await repo.get_campaign(db, campaign_id)
    if not campaign:
        raise ServiceError("campaign_not_found", "Кампания не найдена", status=404)
    if campaign["status"] != "draft":
        raise ServiceError(
            "campaign_not_draft",
            "Удалять можно только черновики кампаний",
            status=409,
        )
    await repo.delete_campaign(db, campaign_id)


async def open_campaign(db: aiosqlite.Connection, campaign_id: int) -> dict:
    campaign = await repo.get_campaign(db, campaign_id)
    if not campaign:
        raise ServiceError("campaign_not_found", "Кампания не найдена", status=404)
    if int(campaign["closes_at"]) <= repo.now():
        raise ServiceError(
            "campaign_dates_invalid",
            "Срок закрытия уже прошёл — продлите дату закрытия перед открытием",
            status=409,
        )

    for other in await repo.list_campaigns(db):
        if other["status"] == "open" and int(other["id"]) != campaign_id:
            raise ServiceError(
                "campaign_already_open",
                f"Сначала закройте кампанию «{other['title']}»",
                status=409,
            )

    await repo.update_campaign_status(db, campaign_id, "open", closed_at=None)
    await repo.clear_assignments(db, campaign_id, keep_manual=False)
    updated = await repo.get_campaign(db, campaign_id)
    if updated:
        updated["submissions"] = await repo.campaign_submissions_count(db, campaign_id)
    return serialize_campaign(updated or {})


async def close_campaign(db: aiosqlite.Connection, campaign_id: int) -> dict:
    campaign = await repo.get_campaign(db, campaign_id)
    if not campaign:
        raise ServiceError("campaign_not_found", "Кампания не найдена", status=404)
    if campaign["status"] == "closed":
        run = await repo.latest_distribution_run(db, campaign_id)
        return run["summary"] if run else {"campaign_id": campaign_id, "already_closed": True}

    now_ts = repo.now()
    if campaign["status"] == "open":
        if not await repo.close_campaign_atomic(db, campaign_id, now_ts):
            run = await repo.latest_distribution_run(db, campaign_id)
            return run["summary"] if run else {"campaign_id": campaign_id, "already_closed": True}
    else:
        await repo.update_campaign_status(db, campaign_id, "closed", closed_at=now_ts)

    return await run_distribution(db, campaign_id)
