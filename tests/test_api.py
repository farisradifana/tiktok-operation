"""Governance API tests.

Unit tests (always): auth, roles, input validation, review rules. They use a fake pool that fails if any test
reaches the database, so a rejected request is proven to stop before any SQL runs.

Live tests (opt-in, GOV_LIVE_TESTS=1): run the real endpoints against Supabase as role gov_agent (SET ROLE from the
migration owner, see 0003) inside one transaction that is always rolled back, so nothing is written.
"""
from __future__ import annotations

import os

import pytest
from fastapi.testclient import TestClient

from src.api import queries as q
from src.api.app import Keys, Pool, create_app

AGENT = "a" * 40
REVIEWER = "r" * 40


class NoDb:
    closed = False

    def cursor(self, **_):
        raise AssertionError("this request must not reach the database")

    def commit(self):
        raise AssertionError("no commit expected")

    def rollback(self):
        pass


@pytest.fixture()
def client():
    app = create_app(Keys(AGENT, REVIEWER), Pool(lambda: NoDb()))
    return TestClient(app, raise_server_exceptions=False)


def h(key):
    return {"X-API-Key": key}


# ----------------------------------------------------------------------------- keys and roles
def test_keys_must_be_long_and_different():
    with pytest.raises(RuntimeError):
        Keys("short", REVIEWER)
    with pytest.raises(RuntimeError):
        Keys(AGENT, "")
    with pytest.raises(RuntimeError):
        Keys(AGENT, AGENT)
    k = Keys(AGENT, REVIEWER)
    assert (k.role(AGENT), k.role(REVIEWER), k.role("x" * 40), k.role(None), k.role("")) == \
        ("agent", "reviewer", None, None, None)


def test_health_is_open_and_says_fictional(client):
    r = client.get("/health")
    assert r.status_code == 200 and "Fictional" in r.json()["note"]


@pytest.mark.parametrize("path", ["/sellers/S00025/risk", "/risk/queue", "/policies/search?q=refund",
                                  "/reports/daily", "/models/active", "/metrics/operations", "/reviews"])
def test_missing_or_wrong_key_is_401(client, path):
    assert client.get(path).status_code == 401
    assert client.get(path, headers=h("b" * 40)).status_code == 401


def test_agent_key_cannot_decide_or_list_reviews(client):
    assert client.get("/reviews", headers=h(AGENT)).status_code == 403
    body = {"decision": "approved", "reviewer": "Ana R"}
    assert client.post("/reviews/1/decision", json=body, headers=h(AGENT)).status_code == 403


def test_reviewer_key_cannot_write_audit_log(client):
    assert client.post("/audit/executions", json=_execution(), headers=h(REVIEWER)).status_code == 403


# ----------------------------------------------------------------------------- validation (never reaches the DB)
@pytest.mark.parametrize("path", [
    "/sellers/S0025/risk", "/sellers/X00025/profile", "/sellers/S00025'--/risk", "/sellers/s00025/products",
    "/sellers/S00025/products?limit=500", "/risk/queue?priority=P9", "/risk/queue?limit=0",
    "/policies/search?q=a", "/policies/search?q=" + "x" * 301, "/policies/search?q=ok&doc_types=secret",
    "/policies/code/drop%20table", "/metrics/operations?month=2026-13", "/metrics/operations?month=1;select",
    "/reports/everything",
])
def test_bad_input_is_422_or_404(client, path):
    assert client.get(path, headers=h(AGENT)).status_code in (404, 422)


def _execution(**over):
    e = {"channel": "chat", "intent": "investigation", "agent": "investigation", "input_text": "Investigate seller S00025",
         "seller_id": "S00025", "model_id": "models/gemini-3.6-flash", "status": "success",
         "recommended_action": "fund_hold", "confidence": 0.7,
         "findings": [{"finding_type": "confirmed", "statement": "3 confirmed violations", "evidence": ["violation:V000001"]}]}
    e.update(over)
    return e


@pytest.mark.parametrize("bad", [
    {"agent": "root"}, {"recommended_action": "delete_seller"}, {"confidence": 1.5}, {"seller_id": "S1"},
    {"input_text": ""}, {"input_text": "x" * 2001}, {"status": "ok"},
    {"findings": [{"finding_type": "rumour", "statement": "x"}]}, {"channel": "telegram"},
])
def test_audit_payload_validation(client, bad):
    assert client.post("/audit/executions", json=_execution(**bad), headers=h(AGENT)).status_code == 422


@pytest.mark.parametrize("body", [
    {"decision": "modified", "reviewer": "Ana R"},                                   # modified needs final_action
    {"decision": "approved", "final_action": "warning", "reviewer": "Ana R"},        # approved takes the recommendation
    {"decision": "approved", "reviewer": "<script>"},                                # reviewer name allow-list
    {"decision": "executed", "reviewer": "Ana R"},
])
def test_decision_validation(client, body):
    assert client.post("/reviews/1/decision", json=body, headers=h(REVIEWER)).status_code == 422


# ----------------------------------------------------------------------------- review rules (pure)
def test_review_priority_rules():
    assert q.review_priority("permanent_ban", "low") == "critical"
    assert q.review_priority("warning", "critical") == "critical"
    assert q.review_priority("fund_hold", "low") == "high"
    assert q.review_priority("warning", "high") == "high"
    assert q.review_priority("warning", None) == "normal"
    assert set(q.NO_REVIEW_ACTIONS).isdisjoint(q.SEVERE_ACTIONS + q.RESTRICTIVE_ACTIONS)


def test_month_bounds_wrap_years():
    from datetime import date
    assert q._month_bounds("2026-01", date(2026, 12, 12)) == (date(2026, 1, 1), date(2026, 2, 1), date(2025, 12, 1))
    assert q._month_bounds("2026-12", date(2026, 12, 12)) == (date(2026, 12, 1), date(2027, 1, 1), date(2026, 11, 1))
    assert q._month_bounds(None, date(2026, 12, 12))[0] == date(2026, 12, 1)


def test_queries_module_has_no_string_formatted_sql():
    """Every SQL call gets a literal string or a psycopg2.sql composition; values go only in the args."""
    import ast
    import inspect
    tree = ast.parse(inspect.getsource(q))
    calls = 0
    for node in ast.walk(tree):
        if not isinstance(node, ast.Call) or not node.args:
            continue
        f = node.func
        name = f.attr if isinstance(f, ast.Attribute) else getattr(f, "id", "")
        if name not in ("_one", "_all", "execute"):
            continue
        first = node.args[1] if name in ("_one", "_all") else node.args[0]
        calls += 1
        ok = (isinstance(first, ast.Constant) and isinstance(first.value, str)) or (
            isinstance(first, ast.Name) and first.id == "q") or (  # q = sql.SQL(...).format(Identifier...)
            isinstance(first, ast.Call) and isinstance(first.func, ast.Attribute) and first.func.attr == "format"
            and isinstance(first.func.value, ast.Call) and getattr(first.func.value.func, "attr", "") == "SQL")
        assert ok, f"SQL built from non-literal text at line {node.lineno}"
    assert calls > 30


# ----------------------------------------------------------------------------- live (opt-in, rolled back)
def test_an_empty_policy_search_lists_the_documents(monkeypatch):
    docs = [{"title": "Product Safety Policy", "policy_codes": "FP-SAFE-07"}]
    monkeypatch.setattr(q, "_all", lambda cur, query, args=None: docs if "distinct title" in str(query) else [])
    out = q.policy_search(None, "late dispatch", ["policy", "sop"], 5)
    assert out["results"] == [] and out["evidence"] == [] and out["available_documents"] == docs
    hit = [{"chunk_id": "DOC-1-001"}]
    monkeypatch.setattr(q, "_all", lambda cur, query, args=None: hit)
    assert "available_documents" not in q.policy_search(None, "refund", ["policy"], 5)


live = pytest.mark.skipif(os.getenv("GOV_LIVE_TESTS") != "1", reason="set GOV_LIVE_TESTS=1 to run against Supabase")


class RolledBack:
    """One owner connection switched to role gov_agent; commit/rollback are no-ops until the test ends."""

    def __init__(self):
        from src.db.conn import connect
        self.real = connect()
        with self.real.cursor() as cur:
            cur.execute("set local role gov_agent")
        self.closed = False

    def cursor(self, **kw):
        return self.real.cursor(**kw)

    def commit(self):
        pass

    def rollback(self):
        pass

    def end(self):
        self.real.rollback()
        self.real.close()


@pytest.fixture()
def live_client():
    conn = RolledBack()
    app = create_app(Keys(AGENT, REVIEWER), Pool(lambda: conn))
    try:
        yield TestClient(app, raise_server_exceptions=True)
    finally:
        conn.end()


@live
def test_live_read_endpoints(live_client):
    c, a = live_client, h(AGENT)
    risk = c.get("/sellers/S00025/risk", headers=a).json()
    assert risk["seller_id"] == "S00025" and risk["evidence"]
    prof = c.get("/sellers/S00025/profile", headers=a).json()
    assert {"transactions", "recent_violations", "recent_enforcement", "evidence"} <= prof.keys()
    assert c.get("/sellers/S99999/risk", headers=a).status_code == 404
    assert c.get("/sellers/S00025/products?limit=3", headers=a).json()["products"]
    assert len(c.get("/risk/queue?priority=P1&limit=5", headers=a).json()["sellers"]) == 5
    hits = c.get("/policies/search", params={"q": "chargeback refund abuse"}, headers=a).json()
    assert hits["results"] and all(r["is_marked_fictional"] for r in hits["results"])
    empty = c.get("/policies/search", params={"q": "late dispatch"}, headers=a).json()
    assert not empty["results"] and any("FP-SAFE-07" in d["policy_codes"] for d in empty["available_documents"])
    ops = c.get("/metrics/operations?month=2026-11", headers=a).json()
    assert ops["violations"]["by_type"] and ops["investigations"]["summary"]
    for kind in ("daily", "weekly", "high_risk", "sla", "automation"):
        assert c.get(f"/reports/{kind}", headers=a).status_code == 200, kind
    assert len(c.get("/models/active", headers=a).json()["models"]) == 2


@live
def test_live_audit_review_flow(live_client):
    c = live_client
    out = c.post("/audit/executions", json=_execution(), headers=h(AGENT)).json()
    assert out["requires_review"] and out["review_id"]
    rid = out["review_id"]
    queue = c.get("/reviews", headers=h(REVIEWER)).json()["reviews"]
    assert any(r["review_id"] == rid for r in queue)
    d = c.post(f"/reviews/{rid}/decision", headers=h(REVIEWER),
               json={"decision": "modified", "final_action": "warning", "reviewer": "Ana R", "feedback": "too strong"})
    assert d.status_code == 200 and d.json()["is_override"] is True and d.json()["final_action"] == "warning"
    again = c.post(f"/reviews/{rid}/decision", headers=h(REVIEWER), json={"decision": "approved", "reviewer": "Ana R"})
    assert again.status_code == 409
    low = c.post("/audit/executions", json=_execution(recommended_action="monitor"), headers=h(AGENT)).json()
    assert low["requires_review"] is False and low["review_id"] is None
    unknown = c.post("/audit/executions", json=_execution(seller_id="S99999"), headers=h(AGENT))
    assert unknown.status_code == 201   # unknown seller IDs are dropped, the run is still logged
