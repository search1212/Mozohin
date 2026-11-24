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
    """Последняя кампания; просроченная открытая закрывается автоматически."""
    campaign = await repo.latest_campaign(db)
    if not campaign:
        return None
    if campaign["status"] == "open" and repo.now() >= int(campaign["closes_at"]):
        log.info("кампания %s закрыта автоматически по сроку", campaign["id"])
        await close_campaign(db, int(campaign["id"]))
        campaign = await repo.get_campaign(db, int(campaign["id"]))
    if not campaign:
        return None
    campaign["submissions"] = await repo.campaign_submissions_count(db, int(campaign["id"]))
    return serialize_campaign(campaign)


async def create_campaign(db: aiosqlite.Connection, payload: dict) -> dict:
    title = (payload.get("title") or "").strip()
    if len(title) < 3:
        raise ServiceError("campaign_title_invalid", "Название кампании: минимум 3 символа")
    try:
        opens_at = int(payload.get("opens_at") or repo.now())
        closes_at = int(payload.get("closes_at") or 0)
    except (TypeError, ValueError) as exc:
        raise ServiceError("campaign_dates_invalid", "Даты кампании некорректны") from exc
    if closes_at <= opens_at:
        raise ServiceError("campaign_dates_invalid", "Дата закрытия должна быть позже открытия")
    campaign_id = await repo.create_campaign(
        db, title=title, opens_at=opens_at, closes_at=closes_at, status="draft"
    )
    campaign = await repo.get_campaign(db, campaign_id)
    return serialize_campaign(campaign or {})


async def open_campaign(db: aiosqlite.Connection, campaign_id: int) -> dict:
    campaign = await repo.get_campaign(db, campaign_id)
    if not campaign:
        raise ServiceError("campaign_not_found", "Кампания не найдена", status=404)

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
    return serialize_campaign(updated or {})


async def close_campaign(db: aiosqlite.Connection, campaign_id: int) -> dict:
    campaign = await repo.get_campaign(db, campaign_id)
    if not campaign:
        raise ServiceError("campaign_not_found", "Кампания не найдена", status=404)
    if campaign["status"] == "closed":
        run = await repo.latest_distribution_run(db, campaign_id)
        return run["summary"] if run else {"campaign_id": campaign_id, "already_closed": True}

    await repo.update_campaign_status(db, campaign_id, "closed", closed_at=repo.now())
    summary = await run_distribution(db, campaign_id)
    return summary
