"""HTML dashboard (dashboard/web): JSON endpoints, input validation, CSRF and security headers, view model, graph
layout. Runs offline: a fake Store runner stands in for the read-only database, and fake ask/review callables stand
in for the agents and the Governance API, so no question or decision leaves the test."""
from __future__ import annotations

import types
import warnings
from datetime import date

import pandas as pd
import pytest

warnings.filterwarnings("ignore", category=DeprecationWarning)

from fastapi.testclient import TestClient  # noqa: E402

from dashboard.queries import agent_chat as chat  # noqa: E402
from dashboard.queries import review_api  # noqa: E402
from dashboard.queries.db import DataUnavailable  # noqa: E402
from dashboard.web import graph as g  # noqa: E402
from dashboard.web import view as v  # noqa: E402
from dashboard.web.data import Store, TTLCache  # noqa: E402
from dashboard.web.server import create_app  # noqa: E402

H = {"X-Requested-With": "tt-dashboard"}
SID = "dash-0123456789abcdef"


def _options() -> pd.DataFrame:
    return pd.DataFrame([{"as_of": date(2026, 12, 12), "data_start": date(2025, 1, 1),
                          "etl_batch_id": "etl_test", "cats": ["Electronics", "Fashion"],
                          "vtypes": ["counterfeit", "fake_reviews"], "inv_status": ["open", "closed"],
                          "teams": ["Trust & Safety Ops"]}])


def _runner(calls: list | None = None):
    def run(name, params):
        if calls is not None:
            calls.append(name)
        if name == "OPTIONS":
            return _options()
        if name == "AGENT_RUN":
            return pd.DataFrame()
        raise DataUnavailable("offline test")
    return run


class FakeReviews:
    DECISIONS = review_api.DECISIONS
    ACTIONS = review_api.ACTIONS
    ReviewUnavailable = review_api.ReviewUnavailable
    ReviewRejected = review_api.ReviewRejected

    def __init__(self):
        self.calls = []

    def decide(self, review_id, decision, reviewer, final_action=None, feedback=None):
        self.calls.append((review_id, decision, reviewer, final_action, feedback))
        if review_id == 7:
            raise review_api.ReviewRejected(409, "already decided")
        return {"status": decision, "final_action": final_action or "warning"}

    def reviews(self, status="pending", limit=100):
        raise review_api.ReviewUnavailable("offline test")


@pytest.fixture()
def env(monkeypatch):
    monkeypatch.delenv("ASK_RATE_LIMIT", raising=False)
    asked, rv = [], FakeReviews()

    def fake_ask(question, session_id):
        asked.append((question, session_id))
        if question == "boom":
            raise chat.AgentUnavailable("agents down")
        return chat.Reply(text="**ok**", execution_id=None, review_id=None, requires_review=False, audit_logged=True)

    app = create_app(Store(runner=_runner()), ask=fake_ask, reviews=rv)
    return types.SimpleNamespace(c=TestClient(app), asked=asked, reviews=rv)


# ---- pages, headers, validation ----------------------------------------------------------------------------------


def test_index_and_static_have_security_headers(env):
    r = env.c.get("/")
    assert r.status_code == 200 and "/static/app.js" in r.text and "Fictional simulation" in r.text
    csp = r.headers["content-security-policy"]
    assert "frame-ancestors 'none'" in csp and "unsafe-eval" not in csp
    directives = dict(d.strip().split(" ", 1) for d in csp.split(";"))
    # Only 'self' plus Cloudflare Web Analytics' beacon host may run scripts; no inline script, no wildcard.
    assert directives["script-src"] == "'self' https://static.cloudflareinsights.com"
    assert directives["connect-src"] == "'self' https://cloudflareinsights.com"
    assert r.headers["x-frame-options"] == "DENY" and r.headers["x-content-type-options"] == "nosniff"
    assert env.c.get("/seller-risk").status_code == 200
    assert env.c.get("/nope").status_code == 404
    assert env.c.get("/static/app.js").headers["cache-control"] == "no-cache"


def test_index_has_no_inline_script(env):
    html = env.c.get("/").text
    assert "<script>" not in html and "onclick=" not in html


def test_options_lists_pages_and_no_store(env):
    r = env.c.get("/api/options")
    assert r.status_code == 200 and r.headers["cache-control"] == "no-store"
    d = r.json()
    assert d["as_of"] == "2026-12-12" and d["etl_batch_id"] == "etl_test"
    slugs = [p["slug"] for p in d["pages"]]
    assert {"overview", "seller-risk", "ask-agents", "human-review", "data-architecture"} <= set(slugs)
    assert all(isinstance(o, list) and len(o) == 2 for o in d["lists"]["vtypes"])


@pytest.mark.parametrize("page,query", [
    ("overview", "seller=bad"), ("overview", "cats=Nope"), ("overview", "period=XX"), ("operations", "teams=Nope"),
    ("overview", "from=2026-13-01&period=Custom"), ("data-architecture", "layer=" + "x" * 61),
    ("data-architecture", "layer=a;drop")])
def test_bad_filters_and_args_are_400(env, page, query):
    assert env.c.get(f"/api/page/{page}?{query}").status_code == 400


def test_unknown_page_and_drill_are_404(env):
    assert env.c.get("/api/page/nope").status_code == 404
    assert env.c.get("/api/drill/overview/nope?value=x").status_code == 404


def test_database_down_is_503_with_generic_detail(env):
    r = env.c.get("/api/page/overview")
    assert r.status_code == 503
    d = r.json()
    assert d["kind"] == "unavailable" and "offline test" not in d["detail"]


def test_ask_page_needs_no_database(env):
    r = env.c.get("/api/page/ask-agents")
    assert r.status_code == 200
    chat_block = r.json()["blocks"][0]
    assert chat_block["kind"] == "chat" and chat_block["max_chars"] == chat.MAX_CHARS
    assert len(chat_block["suggestions"]) == 5


def test_human_review_shows_error_when_api_is_down(env):
    r = env.c.get("/api/page/human-review")
    assert r.status_code == 200
    kinds = [b.get("kind") for b in r.json()["blocks"]]
    assert "error" in kinds or any(e.get("kind") == "error" for b in r.json()["blocks"] for e in b.get("body", []))


# ---- POST protection ----------------------------------------------------------------------------------------------


def test_post_without_header_is_403(env):
    assert env.c.post("/api/ask", json={"question": "hello", "session_id": SID}).status_code == 403
    assert env.c.post("/api/reviews/1/decision", json={"decision": "approved", "reviewer": "Ann"}).status_code == 403
    assert env.asked == [] and env.reviews.calls == []


def test_post_from_foreign_origin_is_403(env):
    r = env.c.post("/api/ask", json={"question": "hello", "session_id": SID},
                   headers={**H, "Origin": "https://evil.example"})
    assert r.status_code == 403 and env.asked == []


def test_post_from_same_origin_passes(env):
    r = env.c.post("/api/ask", json={"question": "hello", "session_id": SID},
                   headers={**H, "Origin": "http://testserver"})
    assert r.status_code == 200 and r.json()["text"] == "**ok**"


def test_ask_validates_session_and_reports_agent_errors(env):
    assert env.c.post("/api/ask", json={"question": "hello", "session_id": "x"}, headers=H).status_code == 400
    assert env.c.post("/api/ask", json={"question": "hello", "session_id": "dash-XYZ"}, headers=H).status_code == 400
    r = env.c.post("/api/ask", json={"question": "boom", "session_id": SID}, headers=H)
    assert r.status_code == 502 and r.json()["kind"] == "agent" and r.json()["hint"]
    assert env.asked == [("boom", SID)]


def test_session_ids_are_counted_by_the_cap(env):
    sid = env.c.get("/api/session").json()["session_id"]
    assert sid.startswith("dash-") and len(sid) == 21


def test_review_decision_validation_and_forwarding(env):
    post = lambda rid, body: env.c.post(f"/api/reviews/{rid}/decision", json=body, headers=H)  # noqa: E731
    assert post(1, {"decision": "nuke", "reviewer": "Ann"}).status_code == 400
    assert post(1, {"decision": "modified", "final_action": "explode", "reviewer": "Ann"}).status_code == 400
    assert post(1, {"decision": "approved", "reviewer": " A "}).status_code == 400
    assert post(0, {"decision": "approved", "reviewer": "Ann"}).status_code == 400
    assert env.reviews.calls == []
    r = post(5, {"decision": "approved", "final_action": "permanent_ban", "reviewer": "Ann", "feedback": "fine"})
    assert r.status_code == 200 and r.json()["status"] == "approved"
    assert env.reviews.calls[-1] == (5, "approved", "Ann", None, "fine")  # approved never carries a final action
    assert post(7, {"decision": "rejected", "final_action": "none", "reviewer": "Ann"}).status_code == 409


# ---- view model, cache, graph -------------------------------------------------------------------------------------


def test_clean_makes_json_safe_values():
    import numpy as np
    out = v.clean({"a": np.int64(3), "b": float("nan"), "c": pd.Timestamp("2026-01-02"), "d": [np.float32(1.5)],
                   "e": pd.NaT, "f": np.bool_(True)})
    assert out == {"a": 3, "b": None, "c": "2026-01-02T00:00:00", "d": [1.5], "e": None, "f": True}


def test_table_escapes_and_sends_only_selected_keys():
    df = pd.DataFrame([{"review_id": 1, "secret": "x", "name": "<script>alert(1)</script>"}])
    t = v.table(df, "Queue", select={"form": "review", "slot": "s"}, keys=["review_id", "name"])
    assert "<script>" not in t["html"] and "&lt;script&gt;" in t["html"]
    assert t["rows"] == [{"review_id": 1, "name": "<script>alert(1)</script>"}]


def test_card_centres_title_when_it_leads_with_a_table():
    df = pd.DataFrame([{"a": 1}])
    c = v.Card("T").add(v.cols([v.table(df, "x")], [v.note("n")]))
    assert c.to_dict()["centre"] is True
    assert v.Card("T").add(v.note("n")).to_dict()["centre"] is False


def test_ttl_cache_reuses_and_expires(monkeypatch):
    calls = []
    cache = TTLCache(ttl_s=10, size=2)
    clock = [100.0]
    monkeypatch.setattr("dashboard.web.data.time.monotonic", lambda: clock[0])
    make = lambda: calls.append(1) or len(calls)  # noqa: E731
    assert cache.get("k", make) == 1 and cache.get("k", make) == 1
    clock[0] += 11
    assert cache.get("k", make) == 2


def test_graph_layout_orders_ranks_left_to_right():
    gr = g.Graph()
    gr.node("a", "Seller", "seller")
    gr.node("b", "Product", "product")
    gr.node("c", "Violation", "violation")
    gr.edge("a", "b", "sells")
    gr.edge("b", "c", "has")
    el = g.element(gr, "chain")
    xs = {n["id"]: n["x"] for n in el["nodes"]}
    assert el["kind"] == "graph" and xs["a"] < xs["b"] < xs["c"]
    assert len(el["edges"]) == 2 and all(e["d"].startswith("M") for e in el["edges"])
    assert el["width"] > 0 and el["height"] > 0


def test_empty_graph():
    assert g.layout(g.Graph()) == {"width": 0, "height": 0, "nodes": [], "edges": []}


def test_public_origin_is_allowed_behind_the_worker(env, monkeypatch):
    """Behind the Cloudflare Worker the container sees "Host: container"; only WEB_PUBLIC_ORIGIN may POST."""
    body = {"question": "hello", "session_id": SID}
    hdr = {**H, "Host": "container", "Origin": "https://dash.example"}
    assert env.c.post("/api/ask", json=body, headers=hdr).status_code == 403
    monkeypatch.setenv("WEB_PUBLIC_ORIGIN", "https://dash.example/")
    assert env.c.post("/api/ask", json=body, headers=hdr).status_code == 200
    assert env.c.post("/api/ask", json=body, headers={**hdr, "Origin": "https://evil.example"}).status_code == 403
