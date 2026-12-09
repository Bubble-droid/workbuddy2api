"""Time-boxed WorkBuddy model promotions (display-only).

The model catalog publishes ``credits`` as the list price.  A separate
``data.modelPromotions`` section of ``/v3/config`` carries short-lived offers
such as "free for now" or "night discount".  The upstream client displays the
currently effective price, so this module caches the raw promotions per account
and evaluates the active windows on every read.

Ported from the reference panel: ``internal/upstream/client.go``
(``v3ModelPromotion``, ``promoActive``, ``applyModelPromotions``).
"""
from __future__ import annotations

import asyncio
import logging
import time
from datetime import datetime, timedelta, timezone
from typing import Any

import httpx

from codebuddy_proxy.workbuddy_catalog import snapshot_client

log = logging.getLogger(__name__)

# Upstream promotions are always expressed in Asia/Shanghai (UTC+8, no DST).
PROMO_ZONE = timezone(timedelta(hours=8))
PROMO_TTL_SECONDS = 15 * 60
PROMO_FAILURE_RETRY_SECONDS = 60


def _clock(value: Any) -> int | None:
    """Parse an upstream ``HH:MM`` clock value into minutes since midnight."""

    if not isinstance(value, str):
        return None
    parts = value.strip().split(":")
    if len(parts) != 2:
        return None
    try:
        hour, minute = int(parts[0]), int(parts[1])
    except ValueError:
        return None
    return hour * 60 + minute if 0 <= hour <= 24 and 0 <= minute <= 59 else None


def _rfc3339(value: Any) -> datetime | None:
    if not isinstance(value, str) or not value.strip():
        return None
    text = value.strip()
    if text.endswith("Z"):
        text = text[:-1] + "+00:00"
    try:
        parsed = datetime.fromisoformat(text)
    except ValueError:
        return None
    return parsed.astimezone(PROMO_ZONE) if parsed.tzinfo else parsed.replace(tzinfo=PROMO_ZONE)


def promo_active(promo: dict[str, Any], now: datetime | None = None) -> bool:
    """Return whether a promotion applies at ``now``.

    A missing schedule means all-day.  Daily windows are half-open
    ``[start, end)`` and support cross-midnight ranges such as ``23:00→7:50``.
    Malformed bounds are ignored rather than disabling the promotion.
    """

    if promo.get("enabled") is not True:
        return False
    now = (now or datetime.now(PROMO_ZONE)).astimezone(PROMO_ZONE)
    schedule = promo.get("schedule")
    if isinstance(schedule, dict):
        valid_from = _rfc3339(schedule.get("validFrom"))
        if valid_from is not None and now < valid_from:
            return False
        valid_until = _rfc3339(schedule.get("validUntil"))
        if valid_until is not None and now >= valid_until:
            return False
        windows = schedule.get("daily")
        if isinstance(windows, list) and windows:
            current = now.hour * 60 + now.minute
            in_window = False
            for window in windows:
                if not isinstance(window, dict):
                    continue
                start, end = _clock(window.get("start")), _clock(window.get("end"))
                if start is None or end is None:
                    continue
                if (start <= end and start <= current < end) or (start > end and (current >= start or current < end)):
                    in_window = True
                    break
            if not in_window:
                return False
    return True


def active_model_promotions(section: Any, now: datetime | None = None) -> dict[str, dict[str, Any]]:
    """Flatten active promotions into ``{model_id: promo_fields}``.

    When more than one active promotion targets a model the highest priority
    wins; ties keep the first entry, matching the upstream client.
    """

    if not isinstance(section, list) or not section:
        return {}
    now = (now or datetime.now(PROMO_ZONE)).astimezone(PROMO_ZONE)
    best: dict[str, tuple[float, dict[str, Any]]] = {}
    for promo in section:
        if not isinstance(promo, dict) or not promo_active(promo, now):
            continue
        model_ids = promo.get("modelIds")
        if not isinstance(model_ids, list):
            continue
        badge = promo.get("badge") if isinstance(promo.get("badge"), dict) else {}
        discount = promo.get("discount") if isinstance(promo.get("discount"), dict) else {}
        hover = promo.get("hover") if isinstance(promo.get("hover"), dict) else {}
        factor = discount.get("factor")
        priority = promo.get("priority")
        entry = {
            "promo_credits": discount.get("discountedCredits") if isinstance(discount.get("discountedCredits"), str) else None,
            "promo_factor": factor if isinstance(factor, (int, float)) and not isinstance(factor, bool) else None,
            "promo_label": badge.get("label") if isinstance(badge.get("label"), str) else None,
            "promo_note": hover.get("textZh") if isinstance(hover.get("textZh"), str) else None,
        }
        weight = priority if isinstance(priority, (int, float)) and not isinstance(priority, bool) else 0
        for model_id in model_ids:
            if not isinstance(model_id, str) or not model_id:
                continue
            current = best.get(model_id)
            if current is None or weight > current[0]:
                best[model_id] = (weight, entry)
    return {model_id: entry for model_id, (_, entry) in best.items()}


async def fetch_promotions(region: str, endpoint: str, token: str) -> list[dict[str, Any]]:
    """Fetch the raw ``data.modelPromotions`` section from ``/v3/config``."""

    headers = {"Authorization": "Bearer " + token, "Accept": "application/json",
               "X-Requested-With": "XMLHttpRequest"}
    if region == "global":
        origin = "https://www.workbuddy.ai"
        headers.update({"Origin": origin, "Referer": origin + "/", "X-Product": "SaaS",
                        "User-Agent": "WorkBuddyAI/5.5.2"})
    else:
        origin = "https://www.codebuddy.cn"
        headers.update({"Origin": origin, "Referer": origin + "/",
                        "User-Agent": "CLI/2.63.2 CodeBuddy/2.63.2"})
    async with httpx.AsyncClient(timeout=5, follow_redirects=False) as client:
        response = await client.get(endpoint.rstrip("/") + "/v3/config", headers=headers)
        response.raise_for_status()
        document = response.json()
    if not isinstance(document, dict) or document.get("code", 0) != 0:
        return []
    data = document.get("data") if isinstance(document.get("data"), dict) else {}
    section = data.get("modelPromotions")
    return [item for item in section if isinstance(item, dict)] if isinstance(section, list) else []


class ModelPromotions:
    """Cache raw promotions per account; evaluate active offers on each read."""

    def __init__(self, ttl: float = PROMO_TTL_SECONDS, fetch=fetch_promotions):
        self.ttl = max(0, ttl)
        self.fetch = fetch
        self.cache: dict[str, tuple[float, list[dict[str, Any]]]] = {}
        self.retry_after: dict[str, float] = {}
        self.locks: dict[str, asyncio.Lock] = {}

    async def raw(self, client, refresh: bool = False) -> list[dict[str, Any]]:
        try:
            _region, _endpoint, _token, key = snapshot_client(client)
        except (ValueError, AttributeError, TypeError):
            return []
        now = time.time()
        cached = self.cache.get(key)
        if cached and not refresh and now - cached[0] < self.ttl:
            return cached[1]
        if now < self.retry_after.get(key, 0):
            return cached[1] if cached else []
        lock = self.locks.setdefault(key, asyncio.Lock())
        async with lock:
            cached = self.cache.get(key)
            if cached and not refresh and time.time() - cached[0] < self.ttl:
                return cached[1]
            if time.time() < self.retry_after.get(key, 0):
                return cached[1] if cached else []
            try:
                section = await self.fetch(_region, _endpoint, _token)
            except (httpx.HTTPError, ValueError, TypeError, OSError) as exc:
                log.warning("WorkBuddy model promotions fetch failed: %s", type(exc).__name__)
                self.retry_after[key] = time.time() + PROMO_FAILURE_RETRY_SECONDS
                return cached[1] if cached else []
            self.retry_after.pop(key, None)
            self.cache[key] = (time.time(), section)
            return section

    def active(self, section: list[dict[str, Any]], now: datetime | None = None) -> dict[str, dict[str, Any]]:
        return active_model_promotions(section, now)

    async def apply(self, client, models: list[dict[str, Any]], refresh: bool = False) -> None:
        """Merge currently effective promotion fields into catalog entries in place."""

        promos = self.active(await self.raw(client, refresh))
        if not promos:
            return
        for model in models:
            if not isinstance(model, dict):
                continue
            promo = promos.get(model.get("id"))
            if promo:
                model.update({key: value for key, value in promo.items() if value is not None})
