"""Ask-the-agents client: sends a question to the n8n governance workflow's webhook and returns its reply.

Contract of the duplicate workflow (`Governance Webhook` -> ... -> `gov-reply`, response mode "last node"):
    POST {N8N_BASE_URL}/webhook/{N8N_GOVERNANCE_WEBHOOK_PATH}   header X-Webhook-Key
    body  {"chatInput": str, "sessionId": str}
    reply {"output": str, "execution_id": uuid|None, "review_id": int|None, "requires_review": bool|None,
           "audit_logged": bool}
The webhook key is read on the server from .env and never sent to the browser. Only an n8n address on this machine
is accepted. The agents only recommend; enforcement needs a human decision on the Human review page.
"""
from __future__ import annotations

import ipaddress
import logging
import os
import re
import uuid
from dataclasses import dataclass
from urllib.parse import quote, urlsplit

import httpx

log = logging.getLogger(__name__)

MAX_CHARS = 2000
TIMEOUT_S = 300  # agents call an LLM and several tools; hosted answers have taken over 150 s
UUID = re.compile(r"^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$")
SESSION = re.compile(r"^[A-Za-z0-9_.:-]{1,100}$")


class AgentUnavailable(RuntimeError):
    """n8n down, workflow not published, key missing or refused."""


@dataclass(frozen=True)
class Reply:
    text: str
    execution_id: str | None
    review_id: int | None
    requires_review: bool | None
    audit_logged: bool


def local_host(host: str) -> bool:
    host = (host or "").lower()
    if host == "localhost" or host.endswith(".localhost"):
        return True
    try:
        return ipaddress.ip_address(host).is_loopback
    except ValueError:
        return False


def _config() -> tuple[str, str]:
    from dotenv import load_dotenv

    from src.db.conn import ROOT
    load_dotenv(ROOT / ".env")
    base = (os.getenv("N8N_BASE_URL") or "http://127.0.0.1:5678").rstrip("/")
    path = (os.getenv("N8N_GOVERNANCE_WEBHOOK_PATH") or "governance-chat").strip("/")
    key = os.getenv("GOV_WEBHOOK_KEY", "")
    if not key:
        raise AgentUnavailable("GOV_WEBHOOK_KEY is not set in .env")
    parts = urlsplit(base)
    if parts.scheme not in ("http", "https") or not local_host(parts.hostname or ""):
        raise AgentUnavailable("N8N_BASE_URL must point to this machine")
    if not re.fullmatch(r"[A-Za-z0-9_-]{1,80}", path):
        raise AgentUnavailable("N8N_GOVERNANCE_WEBHOOK_PATH is not a valid webhook path")
    return f"{base}/webhook/{quote(path)}", key


def new_session() -> str:
    return "dash-" + uuid.uuid4().hex[:16]


def parse(data) -> Reply:
    """Validate the workflow's reply; anything unexpected becomes a safe, unlogged reply."""
    if isinstance(data, list) and data:
        data = data[0]
    if not isinstance(data, dict):
        raise AgentUnavailable("the workflow returned an unexpected reply")
    text = data.get("output")
    if not isinstance(text, str) or not text.strip():
        raise AgentUnavailable("the workflow returned no answer")
    eid = data.get("execution_id")
    eid = eid if isinstance(eid, str) and UUID.match(eid) else None
    rid = data.get("review_id")
    rid = rid if isinstance(rid, int) and not isinstance(rid, bool) and rid > 0 else None
    rr = data.get("requires_review")
    return Reply(text=text[:20000], execution_id=eid, review_id=rid,
                 requires_review=rr if isinstance(rr, bool) else None,
                 audit_logged=data.get("audit_logged") is True and eid is not None)


def ask(question: str, session_id: str) -> Reply:
    q = (question or "").strip()
    if not 2 <= len(q) <= MAX_CHARS:
        raise ValueError(f"Ask between 2 and {MAX_CHARS} characters.")
    if not SESSION.match(session_id or ""):
        raise ValueError("invalid session id")
    url, key = _config()
    try:
        r = httpx.post(url, json={"chatInput": q, "sessionId": session_id}, headers={"X-Webhook-Key": key},
                       timeout=TIMEOUT_S, follow_redirects=False)
    except httpx.TimeoutException:
        raise AgentUnavailable(f"the agents did not answer within {TIMEOUT_S} s") from None
    except httpx.HTTPError as e:
        log.warning("n8n unreachable: %s", type(e).__name__)
        raise AgentUnavailable("n8n did not answer. Is it running?") from None
    if r.status_code in (401, 403):
        raise AgentUnavailable("n8n refused the webhook key")
    if r.status_code == 404:
        raise AgentUnavailable("the governance workflow is not published (webhook not found)")
    if r.status_code >= 400:
        raise AgentUnavailable(f"the workflow failed (HTTP {r.status_code})")
    try:
        return parse(r.json())
    except ValueError:
        raise AgentUnavailable("the workflow returned an unexpected reply") from None
