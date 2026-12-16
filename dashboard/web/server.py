"""HTML governance dashboard: static HTML/CSS/JS pages plus read-only JSON endpoints (fictional simulation).

Run it with scripts\\web.cmd (binds 127.0.0.1:8502 by default). This is its own small FastAPI app, not part of the
Governance API in src/api: the dashboard endpoints have no API key, and keeping them apart leaves the role-keyed
Governance API exactly as strict as it is.

Security model
- Reads go through gov_reader only (dashboard/queries/db.py), with fixed SQL texts and bound parameters; every
  filter and page parameter is checked against an allow-list before it reaches a query (400 otherwise).
- Two POST routes write nothing themselves: /api/ask relays a question to the local n8n webhook and
  /api/reviews/{id}/decision forwards a decision to the Governance API with the reviewer key. Keys stay on the
  server. Each POST needs a JSON body, the X-Requested-With header and, when the browser sends one, a same-origin
  Origin, so another site cannot post on a visitor's behalf.
- Responses carry a strict Content-Security-Policy (scripts only from this origin), nosniff, no framing.
"""
from __future__ import annotations

import logging
import os
import re
import secrets
from datetime import date
from pathlib import Path
from typing import Callable
from urllib.parse import urlsplit

import plotly
from fastapi import FastAPI, HTTPException, Request
from fastapi.middleware.gzip import GZipMiddleware
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from dashboard.filters import PRESETS, SELLER_ID, Filters, window
from dashboard.metrics.logic import label
from dashboard.queries import agent_chat as chat
from dashboard.queries import ask_limits
from dashboard.queries import review_api as api
from dashboard.queries.db import DataUnavailable
from dashboard.web import view as v
from dashboard.web.data import Store
from dashboard.web.pages import (
    ai_automation,
    ask_agents,
    data_architecture,
    human_review,
    investigations,
    operations,
    overview,
    product_compliance,
    seller_risk,
)

log = logging.getLogger("dashboard.web")
HERE = Path(__file__).parent
STATIC = HERE / "static"
PLOTLY_JS = Path(plotly.__file__).parent / "package_data" / "plotly.min.js"

RISK = ["low", "medium", "high", "critical"]
MULTI = ("cats", "vtypes", "risk", "inv_status", "teams")
PAGE_ARGS = ("layer", "base", "metric", "dim", "kg", "table")
SESSION = re.compile(r"^dash-[0-9a-f]{16}$")  # the dash- prefix is what the site-wide question cap counts
CSRF_HEADER = "tt-dashboard"

# slug -> (module, title, icon, group, filters that apply)
PAGES: dict[str, tuple] = {
    "overview": (overview, "Executive overview", "dashboard", "Monitor", {"seller", "cats", "vtypes", "risk"}),
    "seller-risk": (seller_risk, "Seller risk", "person_alert", "Monitor", {"seller", "cats", "vtypes", "risk"}),
    "product-compliance": (product_compliance, "Product compliance", "inventory_2", "Monitor",
                           {"seller", "cats", "vtypes", "risk"}),
    "investigations": (investigations, "Investigations", "manage_search", "Operate",
                       {"seller", "cats", "vtypes", "risk", "inv_status", "teams"}),
    "operations": (operations, "Operational efficiency", "speed", "Operate", {"teams"}),
    "ai-automation": (ai_automation, "AI automation", "smart_toy", "Operate", {"teams"}),
    "ask-agents": (ask_agents, "Ask the agents", "forum", "Operate", set()),
    "human-review": (human_review, "Human review", "how_to_reg", "Operate", set()),
    "data-architecture": (data_architecture, "Data architecture", "account_tree", "Govern", {"cats", "vtypes", "risk"}),
}

# Cloudflare Web Analytics (free): on the hosted site Cloudflare injects its beacon script, which loads from
# static.cloudflareinsights.com and reports to cloudflareinsights.com. Only those two hosts are allowed besides 'self'.
CF_ANALYTICS_SCRIPT = "https://static.cloudflareinsights.com"
CF_ANALYTICS_REPORT = "https://cloudflareinsights.com"
CSP = (f"default-src 'self'; script-src 'self' {CF_ANALYTICS_SCRIPT}; style-src 'self' 'unsafe-inline'; "
       f"img-src 'self' data: blob:; font-src 'self'; connect-src 'self' {CF_ANALYTICS_REPORT}; object-src 'none'; "
       "base-uri 'none'; form-action 'self'; frame-ancestors 'none'")


class BadRequest(ValueError):
    """A filter or page parameter outside its allow-list."""


class AskBody(BaseModel):
    question: str = Field(min_length=1, max_length=chat.MAX_CHARS + 200)
    session_id: str = Field(min_length=1, max_length=40)


class DecisionBody(BaseModel):
    decision: str = Field(max_length=20)
    final_action: str | None = Field(default=None, max_length=40)
    reviewer: str = Field(max_length=80)
    feedback: str | None = Field(default=None, max_length=2000)


# ---- filters ------------------------------------------------------------------------------------------------------


def _list(q, key: str, allowed: list[str]) -> tuple[str, ...]:
    raw = q.get(key) or ""
    vals = tuple(dict.fromkeys(x for x in raw.split(",") if x))
    if len(vals) > 50 or any(x not in allowed for x in vals):
        raise BadRequest(f"unknown {key} value")
    return vals


def _date(s: str | None) -> date | None:
    if not s:
        return None
    try:
        return date.fromisoformat(s[:10])
    except ValueError:
        raise BadRequest("dates must be YYYY-MM-DD") from None


def parse_filters(q, opts: dict, applies: set[str]) -> Filters:
    """Filters from the query string; everything is checked against the options lists. Filters that do not apply to
    the page are ignored, as in the Streamlit sidebar."""
    preset = q.get("period") or "90D"
    if preset not in PRESETS:
        raise BadRequest("unknown period")
    as_of, data_start = opts["as_of"], opts["data_start"]
    custom = None
    if preset == "Custom":
        a, b = _date(q.get("from")), _date(q.get("to"))
        if a and b:
            if b < a:
                raise BadRequest("end before start")
            custom = (a, b)
    start, end = window(preset, as_of, data_start, custom)
    seller = (q.get("seller") or "").strip().upper() or None
    if seller is not None and not SELLER_ID.match(seller):
        raise BadRequest("seller id must look like S00025")
    allowed = {"cats": opts["cats"], "vtypes": opts["vtypes"], "risk": RISK, "inv_status": opts["inv_status"],
               "teams": opts["teams"]}
    vals = {k: _list(q, k, allowed[k]) if k in applies else () for k in MULTI}
    return Filters(start=start, end=end, preset=preset, seller=seller if "seller" in applies else None,
                   as_of=as_of, **vals)


def page_args(q) -> dict:
    out = {}
    for k in PAGE_ARGS:
        x = q.get(k)
        if x is not None:
            if len(x) > 60 or not re.fullmatch(r"[A-Za-z0-9_\-]*", x):
                raise BadRequest(f"invalid {k}")
            out[k] = x
    return out


# ---- app ----------------------------------------------------------------------------------------------------------


def create_app(store: Store | None = None, *, ask: Callable = chat.ask, reviews=api) -> FastAPI:
    """store, ask and reviews are injectable for tests."""
    store = store or Store()
    app = FastAPI(title="Governance dashboard (fictional simulation)", docs_url=None, redoc_url=None,
                  openapi_url=None)
    app.add_middleware(GZipMiddleware, minimum_size=2048)  # plotly.min.js is 4.8 MB raw

    @app.middleware("http")
    async def headers(request: Request, call_next):
        if request.method == "POST":
            bad = _csrf(request)
            if bad:
                return JSONResponse({"detail": bad}, status_code=403)
        resp = await call_next(request)
        resp.headers["Content-Security-Policy"] = CSP
        resp.headers["X-Content-Type-Options"] = "nosniff"
        resp.headers["Referrer-Policy"] = "same-origin"
        resp.headers["X-Frame-Options"] = "DENY"
        resp.headers["Permissions-Policy"] = "camera=(), microphone=(), geolocation=()"
        if request.url.path.startswith("/api/"):
            resp.headers["Cache-Control"] = "no-store"
        elif request.url.path.startswith("/static/") or request.url.path in ("/", "") or "." not in request.url.path:
            resp.headers.setdefault("Cache-Control", "no-cache")  # revalidate (ETag), so a new deploy shows at once
        return resp

    @app.exception_handler(DataUnavailable)
    async def _unavailable(request: Request, exc: DataUnavailable):
        log.warning("database unavailable: %s", type(exc).__name__)
        return JSONResponse({"detail": "The read-only database did not answer. Retry in a moment.",
                             "kind": "unavailable"}, status_code=503)

    @app.exception_handler(BadRequest)
    async def _bad(request: Request, exc: BadRequest):
        return JSONResponse({"detail": str(exc)}, status_code=400)

    def options() -> dict:
        return store.options()

    def ctx_for(request: Request, slug: str) -> tuple[v.Ctx, tuple]:
        if slug not in PAGES:
            raise HTTPException(404, "unknown page")
        spec = PAGES[slug]
        f = parse_filters(request.query_params, options(), spec[4])
        return v.Ctx(store, f, page_args(request.query_params), request.headers), spec

    # ---- JSON ---------------------------------------------------------------------------------------------------

    @app.get("/healthz")
    def healthz():
        return {"ok": True}

    @app.get("/api/options")
    def api_options():
        o = options()
        return {"as_of": o["as_of"].isoformat(), "data_start": o["data_start"].isoformat(),
                "etl_batch_id": o.get("etl_batch_id"), "presets": list(PRESETS),
                "lists": {"cats": _labelled(o["cats"]), "vtypes": _labelled(o["vtypes"]), "risk": _labelled(RISK),
                          "inv_status": _labelled(o["inv_status"]), "teams": _labelled(o["teams"])},
                "pages": [{"slug": s, "title": t, "icon": i, "group": g, "applies": sorted(a)}
                          for s, (_, t, i, g, a) in PAGES.items()]}

    @app.get("/api/page/{slug}")
    def api_page(slug: str, request: Request):
        ctx, spec = ctx_for(request, slug)
        return v.clean(spec[0].build(ctx))

    @app.get("/api/drill/{slug}/{name}")
    def api_drill(slug: str, name: str, request: Request, value: str = ""):
        ctx, spec = ctx_for(request, slug)
        fn = spec[0].DRILLS.get(name)
        if fn is None:
            raise HTTPException(404, "unknown drill-down")
        if len(value) > 80:
            raise BadRequest("value too long")
        return {"blocks": v.clean(fn(ctx, value))}

    @app.post("/api/ask")
    def api_ask(body: AskBody, request: Request):
        if not SESSION.match(body.session_id):
            raise BadRequest("invalid session id")
        try:
            ask_limits.check(request.headers, store.read)
        except ask_limits.LimitReached as e:
            return JSONResponse({"detail": str(e), "kind": "limit"}, status_code=429)
        try:
            reply = ask(body.question, body.session_id)
        except (chat.AgentUnavailable, ValueError) as e:
            hint = ("The agents start with the dashboard and can need a minute after a quiet period. Please try again "
                    "shortly." if ask_limits.limits().enabled else
                    "Start n8n and the Governance API (.\\scripts\\api.cmd), check GOV_WEBHOOK_KEY in .env.")
            return JSONResponse({"detail": str(e), "hint": hint, "kind": "agent"}, status_code=502)
        ctx = v.Ctx(store, None)
        return {"text": reply.text, "review_id": reply.review_id, "audit_logged": reply.audit_logged,
                "details": ask_agents.details(ctx, reply.execution_id)}

    @app.get("/api/session")
    def api_session():
        """A fresh conversation id with the dash- prefix the question cap counts."""
        return {"session_id": "dash-" + secrets.token_hex(8)}

    @app.post("/api/reviews/{review_id}/decision")
    def api_decide(review_id: int, body: DecisionBody):
        if not 0 < review_id < 2**31:
            raise BadRequest("invalid review id")
        if body.decision not in reviews.DECISIONS:
            raise BadRequest("unknown decision")
        fa = None if body.decision == "approved" else body.final_action
        if fa is not None and fa not in reviews.ACTIONS:
            raise BadRequest("unknown final action")
        who = body.reviewer.strip()
        if not 2 <= len(who) <= 80:
            raise BadRequest("Reviewer needs 2 to 80 characters.")
        try:
            out = reviews.decide(review_id, body.decision, who, fa, body.feedback)
        except reviews.ReviewRejected as e:
            return JSONResponse({"detail": e.detail, "status": e.status}, status_code=409 if e.status == 409 else 422)
        except (reviews.ReviewUnavailable, ValueError) as e:
            return JSONResponse({"detail": str(e)}, status_code=502)
        return {"status": out.get("status"), "status_label": label(out.get("status") or ""),
                "final_action": out.get("final_action"), "final_action_label": label(out.get("final_action") or "none")}

    # ---- pages and files ----------------------------------------------------------------------------------------

    app.mount("/static", StaticFiles(directory=STATIC), name="static")

    @app.get("/vendor/plotly.min.js")
    def plotly_js():
        return FileResponse(PLOTLY_JS, media_type="text/javascript",
                            headers={"Cache-Control": "public, max-age=86400"})

    @app.get("/")
    def root():
        return _index()

    @app.get("/{slug}")
    def page(slug: str):
        if slug not in PAGES:
            raise HTTPException(404, "unknown page")
        return _index()

    return app


def _index() -> FileResponse:
    return FileResponse(STATIC / "index.html", media_type="text/html", headers={"Cache-Control": "no-cache"})


def _labelled(values: list[str]) -> list[list[str]]:
    return [[x, label(x)] for x in values]


def _csrf(request: Request) -> str | None:
    """POSTs must come from this page's own script: custom header, JSON body, same origin."""
    if request.headers.get("x-requested-with") != CSRF_HEADER:
        return "missing request header"
    if not (request.headers.get("content-type") or "").startswith("application/json"):
        return "JSON body required"
    origin = request.headers.get("origin")
    if origin:
        host = request.headers.get("x-forwarded-host") or request.headers.get("host") or ""
        same = urlsplit(origin).netloc.lower() == host.split(",")[0].strip().lower()
        if not same and origin.rstrip("/").lower() not in _public_origins():
            return "cross-origin request refused"
    return None


def _public_origins() -> set[str]:
    """Origins allowed besides the request's own host. Behind the Cloudflare Worker the container always sees
    "Host: container", so deploy/start.sh names the public site here (WEB_PUBLIC_ORIGIN, comma-separated)."""
    raw = os.getenv("WEB_PUBLIC_ORIGIN", "")
    return {o.strip().rstrip("/").lower() for o in raw.split(",") if o.strip().startswith(("https://", "http://"))}
