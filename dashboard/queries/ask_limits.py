"""Question limits for Ask the agents on the public dashboard (fictional simulation).

Every answer spends the owner's Gemini quota, so the hosted dashboard limits questions:
- per visitor: ASK_LIMIT_PER_VISITOR_HOUR questions in any rolling hour (default 5), keyed by a hash of the
  visitor's IP address (Cloudflare's CF-Connecting-IP, which the client cannot set);
- whole site: ASK_LIMIT_PER_DAY dashboard questions in any rolling 24 hours (default 100), counted from the audit
  log (governance.ai_agent_executions, sessions started by the dashboard), so a container restart does not reset it.

Limits apply only when ASK_RATE_LIMIT=1 (set by deploy/start.sh in the hosted container). A failed audit-log count
refuses the question: the site cap fails closed.
"""
from __future__ import annotations

import hashlib
import os
import threading
import time
from collections import deque
from dataclasses import dataclass

from dashboard.queries.db import DataUnavailable

HOUR_S = 3600
SESSION_PREFIX = "dash-"  # agent_chat.new_session()
SITE_COUNT_SQL = """select count(*) as n from governance.ai_agent_executions
                    where channel = 'webhook' and session_id like %(prefix)s and created_at > now() - interval '24 hours'"""


class LimitReached(RuntimeError):
    """The visitor or the whole site has used its question allowance."""


@dataclass(frozen=True)
class Limits:
    enabled: bool
    per_visitor_hour: int
    per_day: int


def _int(name: str, default: int) -> int:
    try:
        value = int(os.getenv(name, ""))
    except ValueError:
        return default
    return value if value > 0 else default


def limits() -> Limits:
    return Limits(enabled=os.getenv("ASK_RATE_LIMIT") == "1",
                  per_visitor_hour=_int("ASK_LIMIT_PER_VISITOR_HOUR", 5),
                  per_day=_int("ASK_LIMIT_PER_DAY", 100))


def visitor_key(headers) -> str:
    """A short hash of the visitor's IP, so raw addresses are not kept in memory. Unknown visitors share one key."""
    ip = ""
    if headers is not None:
        ip = (headers.get("Cf-Connecting-Ip") or headers.get("cf-connecting-ip") or "").strip()
    return hashlib.sha256(ip.encode()).hexdigest()[:16] if ip else "unknown"


class VisitorWindow:
    """Rolling one-hour window of question times per visitor, shared by all Streamlit sessions in the process."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._seen: dict[str, deque[float]] = {}

    def take(self, key: str, allowed: int, now: float | None = None) -> None:
        now = time.time() if now is None else now
        with self._lock:
            for k in [k for k, q in self._seen.items() if not q or q[-1] <= now - HOUR_S]:
                del self._seen[k]  # forget visitors idle for an hour
            q = self._seen.setdefault(key, deque())
            while q and q[0] <= now - HOUR_S:
                q.popleft()
            if len(q) >= allowed:
                wait_min = max(1, int((q[0] + HOUR_S - now) // 60) + 1)
                raise LimitReached(f"You have asked {allowed} questions in the last hour. "
                                   f"Please try again in about {wait_min} minutes.")
            q.append(now)


_WINDOW = VisitorWindow()


def site_count(query) -> int:
    """Dashboard questions answered in the last 24 hours, from the audit log."""
    df = query(SITE_COUNT_SQL, {"prefix": SESSION_PREFIX + "%"})
    return int(df.iloc[0]["n"])


def check(headers, query, cfg: Limits | None = None, window: VisitorWindow = _WINDOW) -> None:
    """Raise LimitReached when this question may not be sent. Counts the question against the visitor's hour."""
    cfg = cfg or limits()
    if not cfg.enabled:
        return
    try:
        used = site_count(query)
    except DataUnavailable:
        raise LimitReached("The question limit could not be checked just now. Please try again later.") from None
    if used >= cfg.per_day:
        raise LimitReached("The demo has reached its daily question limit. Please come back tomorrow.")
    window.take(visitor_key(headers), cfg.per_visitor_hour)
