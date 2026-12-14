"""Human-review client: the dashboard's only write path.

Decisions go through the Governance API (`POST /reviews/{id}/decision`) with the reviewer key, never straight to
the database. The API records each decision once (409 on a second attempt) and never executes enforcement.
The key is read on the server from .env and never sent to the browser. Only a loopback API address is accepted.
"""
from __future__ import annotations

import ipaddress
import logging
import os
from typing import Any
from urllib.parse import urlsplit

import httpx

log = logging.getLogger(__name__)

ACTIONS = ("none", "monitor", "request_information", "warning", "listing_removal", "product_restriction",
           "fund_hold", "temporary_suspension", "permanent_ban")
DECISIONS = ("approved", "rejected", "modified")
STATUSES = ("pending", "approved", "rejected", "modified")


class ReviewUnavailable(RuntimeError):
    """API down, key missing, or the API refused the key."""


class ReviewRejected(RuntimeError):
    """The API refused this decision (already decided, not found, invalid)."""

    def __init__(self, status: int, detail: str):
        super().__init__(detail)
        self.status, self.detail = status, detail


def _config() -> tuple[str, str]:
    from dotenv import load_dotenv

    from src.db.conn import ROOT
    load_dotenv(ROOT / ".env")
    base = (os.getenv("GOV_API_URL") or "http://127.0.0.1:8800").rstrip("/")
    key = os.getenv("GOV_REVIEWER_KEY", "")
    if not key:
        raise ReviewUnavailable("GOV_REVIEWER_KEY is not set")
    host = urlsplit(base).hostname or ""
    try:
        loopback = ipaddress.ip_address(host).is_loopback
    except ValueError:
        loopback = host == "localhost"
    if urlsplit(base).scheme not in ("http", "https") or not loopback:
        raise ReviewUnavailable("GOV_API_URL must point to this machine")
    return base, key


def _call(method: str, path: str, **kw) -> Any:
    base, key = _config()
    try:
        r = httpx.request(method, base + path, headers={"X-API-Key": key}, timeout=15, follow_redirects=False, **kw)
    except httpx.HTTPError as e:
        log.warning("review api unreachable: %s", type(e).__name__)
        raise ReviewUnavailable("the Governance API did not answer") from None
    if r.status_code in (401, 403):
        raise ReviewUnavailable("the Governance API refused the reviewer key")
    if r.status_code >= 400:
        try:
            detail = str(r.json().get("detail", "request refused"))
        except ValueError:
            detail = "request refused"
        raise ReviewRejected(r.status_code, detail[:300])
    return r.json()


def reviews(status: str = "pending", limit: int = 100) -> list[dict]:
    if status not in STATUSES:
        raise ValueError(status)
    return _call("GET", "/reviews", params={"status": status, "limit": max(1, min(100, int(limit)))})["reviews"]


def decide(review_id: int, decision: str, reviewer: str, final_action: str | None = None,
           feedback: str | None = None) -> dict:
    if decision not in DECISIONS or (final_action is not None and final_action not in ACTIONS):
        raise ValueError("invalid decision")
    body = {"decision": decision, "reviewer": reviewer.strip(), "final_action": final_action,
            "feedback": (feedback or "").strip() or None}
    return _call("POST", f"/reviews/{int(review_id)}/decision", json=body)
