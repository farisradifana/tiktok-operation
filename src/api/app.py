"""Governance API: the only way the n8n agents reach the database.

- Fixed, parameterized queries only (src/api/queries.py). No endpoint accepts SQL.
- Two keys in the X-API-Key header: GOV_API_KEY (agent: read + audit log) and GOV_REVIEWER_KEY (human reviewer:
  read + review decisions). Compared in constant time.
- Database role gov_agent (SUPABASE_DB_AGENT_URL): reads schema governance, writes only the audit and review tables.
- No endpoint executes an enforcement action. Enforcement recommendations become pending human reviews.
FICTIONAL simulation: synthetic data and fictional policies.
"""
from __future__ import annotations

import hashlib
import hmac
import logging
import os
import queue
import threading
from collections.abc import Callable, Iterator
from typing import Annotated, Any, Literal

from fastapi import Depends, FastAPI, Header, HTTPException, Path, Query, Request
from fastapi.responses import JSONResponse
from psycopg2.extras import Json, RealDictCursor
from pydantic import BaseModel, Field, field_validator

from src.db.conn import connect

from . import queries as q

log = logging.getLogger("governance-api")

SELLER = r"^S\d{5}$"
POLICY_CODE = r"^[A-Z]{2,4}(-[A-Z0-9]{2,6}){1,3}$"
MONTH = r"^(20\d{2}-(0[1-9]|1[0-2]))?$"  # blank = month of the data as-of date
Action = Literal["none", "monitor", "request_information", "warning", "listing_removal", "product_restriction",
                 "fund_hold", "temporary_suspension", "permanent_ban"]
DocType = Literal["policy", "sop", "operational_report", "incident_report", "rca", "investigation_report",
                  "reviewer_feedback", "email_internal", "email_appeal"]
SellerId = Annotated[str, Path(pattern=SELLER, description="Seller ID, e.g. S00025")]


# ----------------------------------------------------------------------------- settings and auth
class Keys:
    def __init__(self, agent: str, reviewer: str):
        for name, k in (("GOV_API_KEY", agent), ("GOV_REVIEWER_KEY", reviewer)):
            if len(k) < 32:
                raise RuntimeError(f"{name} must be set and at least 32 characters (see .env.example)")
        if hmac.compare_digest(agent, reviewer):
            raise RuntimeError("GOV_API_KEY and GOV_REVIEWER_KEY must differ")
        self._agent, self._reviewer = agent.encode(), reviewer.encode()

    def role(self, presented: str | None) -> str | None:
        if not presented:
            return None
        p = presented.encode()
        # compare against both keys every time, so timing does not reveal which one matched
        a, r = hmac.compare_digest(p, self._agent), hmac.compare_digest(p, self._reviewer)
        return "agent" if a else "reviewer" if r else None


class Pool:
    """Small thread-safe pool of gov_agent connections (sync endpoints run in a thread pool)."""

    def __init__(self, factory: Callable, size: int = 4):
        self._factory, self._q, self._lock = factory, queue.LifoQueue(maxsize=size), threading.Lock()

    def get(self):
        try:
            conn = self._q.get_nowait()
            if not conn.closed:
                return conn
        except queue.Empty:
            pass
        try:
            return self._factory()
        except SystemExit:  # connect() reports configuration and connection errors as SystemExit
            log.error("database connection failed")
            raise HTTPException(503, "database unavailable") from None

    def put(self, conn) -> None:
        if conn.closed:
            return
        try:
            conn.rollback()
            self._q.put_nowait(conn)
        except queue.Full:
            conn.close()


def _agent_conn():
    conn = connect("SUPABASE_DB_AGENT_URL")
    with conn.cursor() as cur:
        cur.execute("set statement_timeout = '15s'")
    conn.commit()
    return conn


# ----------------------------------------------------------------------------- dependencies
# Module level, so FastAPI can resolve the string annotations (from __future__ import annotations).
def _role(request: Request, x_api_key: Annotated[str | None, Header()] = None) -> str:
    r = request.app.state.keys.role(x_api_key)
    if r is None:
        raise HTTPException(401, "missing or invalid X-API-Key")
    return r


def _db(request: Request) -> Iterator:
    pool = request.app.state.pool
    conn = pool.get()
    try:
        yield conn
    finally:
        pool.put(conn)


Role = Annotated[str, Depends(_role)]
Conn = Annotated[Any, Depends(_db)]


# ----------------------------------------------------------------------------- request bodies
class Finding(BaseModel):
    finding_type: Literal["confirmed", "correlation", "hypothesis"]
    statement: str = Field(min_length=1, max_length=2000)
    evidence: list[Annotated[str, Field(max_length=200)]] = Field(default_factory=list, max_length=30)


class Execution(BaseModel):
    n8n_execution_id: str | None = Field(None, max_length=64)
    session_id: str | None = Field(None, max_length=128)
    channel: Literal["chat", "webhook", "api"]
    intent: Literal["risk", "policy", "investigation", "rca", "reporting", "unknown"]
    agent: Literal["risk_detection", "policy_analysis", "investigation", "root_cause_analysis", "reporting", "router"]
    input_text: str = Field(min_length=1, max_length=2000)
    seller_id: str | None = Field(None, pattern=SELLER)
    model_id: str = Field(min_length=1, max_length=120)
    tools_used: list[Annotated[str, Field(max_length=80)]] = Field(default_factory=list, max_length=40)
    evidence: list[Annotated[str, Field(max_length=200)]] = Field(default_factory=list, max_length=100)
    response_text: str | None = Field(None, max_length=20000)
    recommended_action: Action = "none"
    rationale: str | None = Field(None, max_length=4000)
    confidence: float | None = Field(None, ge=0, le=1)
    findings: list[Finding] = Field(default_factory=list, max_length=20)
    status: Literal["success", "error", "blocked"]
    error_message: str | None = Field(None, max_length=500)
    latency_ms: int | None = Field(None, ge=0, le=3_600_000)

    @field_validator("seller_id", mode="before")
    @classmethod
    def _blank_seller(cls, v):
        return v.strip().upper() or None if isinstance(v, str) else v


class Decision(BaseModel):
    decision: Literal["approved", "rejected", "modified"]
    final_action: Action | None = None
    reviewer: str = Field(pattern=r"^[A-Za-z0-9 ._@-]{2,80}$")
    feedback: str | None = Field(None, max_length=2000)


# ----------------------------------------------------------------------------- app
def create_app(keys: Keys | None = None, pool: Pool | None = None) -> FastAPI:
    if keys is None:
        from dotenv import load_dotenv

        from src.db.conn import ROOT
        load_dotenv(ROOT / ".env")
        keys = Keys(os.getenv("GOV_API_KEY", ""), os.getenv("GOV_REVIEWER_KEY", ""))
    pool = pool or Pool(_agent_conn)
    app = FastAPI(title="Governance API (fictional simulation)", version="1.0",
                  description=__doc__, openapi_url="/openapi.json")
    app.state.keys, app.state.pool = keys, pool

    def require(*allowed: str):
        def dep(r: Role) -> str:
            if r not in allowed:
                raise HTTPException(403, "this key may not use this endpoint")
            return r
        return dep

    reader = Depends(require("agent", "reviewer"))

    def cursor(conn):
        return conn.cursor(cursor_factory=RealDictCursor)

    @app.exception_handler(LookupError)
    def _lookup(_: Request, exc: LookupError):
        return JSONResponse({"detail": "data not ready"}, status_code=503)

    @app.exception_handler(Exception)
    def _unexpected(_: Request, exc: Exception):
        log.error("unhandled %s", type(exc).__name__)  # no message: it may contain data
        return JSONResponse({"detail": "internal error"}, status_code=500)

    @app.get("/health")
    def health():
        return {"status": "ok", "note": q.FICTIONAL}

    @app.get("/sellers/{seller_id}/risk", dependencies=[reader])
    def seller_risk(seller_id: SellerId, conn: Conn):
        r = q.seller_risk(cursor(conn), seller_id)
        if not r:
            raise HTTPException(404, "seller not found")
        return r

    @app.get("/sellers/{seller_id}/profile", dependencies=[reader])
    def seller_profile(seller_id: SellerId, conn: Conn):
        r = q.seller_profile(cursor(conn), seller_id)
        if not r:
            raise HTTPException(404, "seller not found")
        return r

    @app.get("/sellers/{seller_id}/products", dependencies=[reader])
    def seller_products(conn: Conn, seller_id: SellerId, limit: Annotated[int, Query(ge=1, le=25)] = 10):
        c = cursor(conn)
        if not q.seller_exists(c, seller_id):
            raise HTTPException(404, "seller not found")
        rows = q.seller_products(c, seller_id, limit)
        return {"seller_id": seller_id, "products": rows, "evidence": [r["evidence"] for r in rows]}

    @app.get("/risk/queue", dependencies=[reader])
    def risk_queue(conn: Conn, priority: Literal["P1", "P2", "P3", "P4", "ALL"] = "ALL",
                   category: Literal["low", "medium", "high", "critical", "all"] = "all",
                   limit: Annotated[int, Query(ge=1, le=50)] = 20):
        return q.risk_queue(cursor(conn), None if priority == "ALL" else priority,
                            None if category == "all" else category, limit)

    @app.get("/policies/search", dependencies=[reader])
    def policy_search(conn: Conn, q_: Annotated[str, Query(alias="q", min_length=2, max_length=300)],
                      doc_types: Annotated[list[DocType] | None, Query()] = None,
                      limit: Annotated[int, Query(ge=1, le=10)] = 5):
        return q.policy_search(cursor(conn), q_, list(doc_types or ["policy", "sop"]), limit)

    @app.get("/policies/code/{code}", dependencies=[reader])
    def policy_code(code: Annotated[str, Path(pattern=POLICY_CODE)], conn: Conn):
        r = q.policy_by_code(cursor(conn), code)
        if not r["results"]:
            raise HTTPException(404, "policy code not found")
        return r

    @app.get("/metrics/operations", dependencies=[reader])
    def operations(conn: Conn, month: Annotated[str | None, Query(pattern=MONTH)] = None):
        return q.operations_metrics(cursor(conn), month or None)

    @app.get("/reports/{kind}", dependencies=[reader])
    def report(kind: Literal["daily", "weekly", "high_risk", "sla", "automation"], conn: Conn):
        return q.report(cursor(conn), kind)

    @app.get("/models/active", dependencies=[reader])
    def models(conn: Conn):
        return {"models": q.active_models(cursor(conn))}

    @app.post("/audit/executions", status_code=201, dependencies=[Depends(require("agent"))])
    def audit(e: Execution, conn: Conn):
        c = cursor(conn)
        if e.seller_id and not q.seller_exists(c, e.seller_id):
            e.seller_id = None  # never trust a model-supplied ID: unknown IDs are dropped, the text keeps the claim
        rec = {"action": e.recommended_action, "rationale": e.rationale, "confidence": e.confidence}
        row = e.model_dump(exclude={"findings"})
        row.update(input_sha256=hashlib.sha256(e.input_text.encode()).hexdigest(),
                   tools_used=Json(e.tools_used), evidence=Json(e.evidence), recommendation=Json(rec),
                   findings=[{**f.model_dump(), "evidence": Json(f.evidence)} for f in e.findings])
        out = q.record_execution(c, row)
        conn.commit()
        return out

    @app.get("/reviews", dependencies=[Depends(require("reviewer"))])
    def reviews(conn: Conn, status: Literal["pending", "approved", "rejected", "modified"] = "pending",
                limit: Annotated[int, Query(ge=1, le=100)] = 50):
        return {"reviews": q.review_queue(cursor(conn), status, limit)}

    @app.post("/reviews/{review_id}/decision", dependencies=[Depends(require("reviewer"))])
    def decide(review_id: Annotated[int, Path(ge=1)], d: Decision, conn: Conn):
        if d.decision == "modified" and d.final_action is None:
            raise HTTPException(422, "final_action is required when the decision is 'modified'")
        if d.decision == "approved" and d.final_action is not None:
            raise HTTPException(422, "final_action is not allowed with 'approved' (the recommendation is applied)")
        r = q.decide_review(cursor(conn), review_id, d.decision, d.final_action, d.reviewer, d.feedback)
        if r["state"] == "missing":
            raise HTTPException(404, "review not found")
        if r["state"] == "decided":
            conn.rollback()
            raise HTTPException(409, "review already decided")
        conn.commit()
        return {k: v for k, v in r.items() if k != "state"}

    return app
