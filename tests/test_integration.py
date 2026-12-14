"""Phase 8: integration checker rules and the dashboard's review client (no database, no network)."""
from __future__ import annotations

from pathlib import Path

import pytest

from dashboard.queries import review_api
from src.integration.check import evidence_ids, expected_priority


@pytest.mark.parametrize("action, risk, prio", [("permanent_ban", "low", "critical"), ("warning", "critical", "critical"),
                                                ("fund_hold", None, "high"), ("warning", "high", "high"),
                                                ("warning", "medium", "normal")])
def test_expected_priority_mirrors_api(action, risk, prio):
    from src.api.queries import review_priority
    assert expected_priority(action, risk) == prio == review_priority(action, risk)


def test_evidence_ids_grouped_by_table():
    ids = evidence_ids(["seller S00025 has V026533 and INV000001", "ENF014936 appealed in APL01888", "P000004"])
    assert ids[("sellers", "seller_id")] == {"S00025"}
    assert ids[("violations", "violation_id")] == {"V026533"}
    assert ids[("investigations", "investigation_id")] == {"INV000001"}
    assert ids[("enforcement", "enforcement_id")] == {"ENF014936"}
    assert ids[("appeals", "appeal_id")] == {"APL01888"}
    assert ids[("products", "product_id")] == {"P000004"}
    assert evidence_ids(None) == {}


@pytest.mark.parametrize("url", ["http://10.0.0.5:8800", "http://example.com", "http://169.254.169.254",
                                 "file:///etc/passwd"])
def test_review_client_refuses_non_loopback(url, monkeypatch):
    monkeypatch.setenv("GOV_API_URL", url)
    monkeypatch.setenv("GOV_REVIEWER_KEY", "k")
    with pytest.raises(review_api.ReviewUnavailable):
        review_api._config()


def test_review_client_needs_key(monkeypatch):
    monkeypatch.setattr("dotenv.load_dotenv", lambda *a, **k: None)
    monkeypatch.setenv("GOV_API_URL", "http://127.0.0.1:8800")
    monkeypatch.delenv("GOV_REVIEWER_KEY", raising=False)
    with pytest.raises(review_api.ReviewUnavailable):
        review_api._config()


def test_review_client_validates_before_sending(monkeypatch):
    monkeypatch.setattr(review_api, "_call", lambda *a, **k: pytest.fail("sent an invalid decision"))
    with pytest.raises(ValueError):
        review_api.decide(1, "execute", "me")
    with pytest.raises(ValueError):
        review_api.decide(1, "modified", "me", final_action="delete_seller")


def test_review_client_maps_conflict(monkeypatch):
    import httpx

    class R:
        status_code = 409

        def json(self):
            return {"detail": "review already decided"}

    monkeypatch.setattr(review_api, "_config", lambda: ("http://127.0.0.1:8800", "k"))
    monkeypatch.setattr(httpx, "request", lambda *a, **k: R())
    with pytest.raises(review_api.ReviewRejected) as e:
        review_api.decide(1, "approved", "Reviewer One")
    assert e.value.status == 409 and "already decided" in e.value.detail


# ---- Ask the agents (dashboard -> n8n webhook) --------------------------------------------------------------------
from dashboard.queries import agent_chat  # noqa: E402

EID = "0b5e8d2a-3c1f-4e8a-9d7b-1a2b3c4d5e6f"


def _ask_app():
    from datetime import date

    from streamlit.testing.v1 import AppTest

    from dashboard.filters import Filters
    at = AppTest.from_file(str(Path(__file__).resolve().parents[1] / "dashboard" / "app_pages" / "ask_agents.py"),
                           default_timeout=30)
    at.session_state["filters"] = Filters(date(2026, 9, 14), date(2026, 12, 12), "90D")
    return at


@pytest.mark.parametrize("host, ok", [("127.0.0.1", True), ("localhost", True), ("astra.localhost", True),
                                      ("::1", True), ("10.0.0.5", False), ("example.com", False),
                                      ("localhost.example.com", False), ("169.254.169.254", False)])
def test_agent_chat_only_local_hosts(host, ok):
    assert agent_chat.local_host(host) is ok


@pytest.mark.parametrize("url", ["http://example.com:5678", "http://10.0.0.5:5678", "ftp://127.0.0.1"])
def test_agent_chat_refuses_remote_n8n(url, monkeypatch):
    monkeypatch.setattr("dotenv.load_dotenv", lambda *a, **k: None)
    monkeypatch.setenv("N8N_BASE_URL", url)
    monkeypatch.setenv("GOV_WEBHOOK_KEY", "k")
    with pytest.raises(agent_chat.AgentUnavailable):
        agent_chat._config()


def test_agent_chat_needs_key(monkeypatch):
    monkeypatch.setattr("dotenv.load_dotenv", lambda *a, **k: None)
    monkeypatch.delenv("GOV_WEBHOOK_KEY", raising=False)
    with pytest.raises(agent_chat.AgentUnavailable):
        agent_chat._config()


def test_agent_chat_parse_reply():
    r = agent_chat.parse({"output": "Seller S00025 is high risk.", "execution_id": EID, "review_id": 7,
                          "requires_review": True, "audit_logged": True})
    assert (r.text, r.execution_id, r.review_id, r.requires_review, r.audit_logged) == \
        ("Seller S00025 is high risk.", EID, 7, True, True)
    # n8n may wrap the item in a list; bad IDs are dropped and the answer counts as not logged
    r = agent_chat.parse([{"output": "x", "execution_id": "1; drop table", "review_id": True, "audit_logged": True}])
    assert r.execution_id is None and r.review_id is None and r.audit_logged is False
    for bad in (None, [], {"output": ""}, {"output": 5}):
        with pytest.raises(agent_chat.AgentUnavailable):
            agent_chat.parse(bad)


def test_agent_chat_validates_before_sending(monkeypatch):
    import httpx
    monkeypatch.setattr(agent_chat, "_config", lambda: ("http://127.0.0.1:5678/webhook/governance-chat", "k"))
    monkeypatch.setattr(httpx, "post", lambda *a, **k: pytest.fail("sent an invalid request"))
    with pytest.raises(ValueError):
        agent_chat.ask("x", "dash-1")
    with pytest.raises(ValueError):
        agent_chat.ask("a" * (agent_chat.MAX_CHARS + 1), "dash-1")
    with pytest.raises(ValueError):
        agent_chat.ask("valid question", "bad id with spaces")


@pytest.mark.parametrize("code, words", [(401, "refused"), (403, "refused"), (404, "not published"), (500, "failed")])
def test_agent_chat_maps_http_errors(code, words, monkeypatch):
    import httpx

    class R:
        status_code = code

        def json(self):
            return {}

    monkeypatch.setattr(agent_chat, "_config", lambda: ("http://127.0.0.1:5678/webhook/governance-chat", "k"))
    monkeypatch.setattr(httpx, "post", lambda *a, **k: R())
    with pytest.raises(agent_chat.AgentUnavailable, match=words):
        agent_chat.ask("Is seller S00025 risky?", "dash-1")


def test_agent_chat_sends_key_only_in_header(monkeypatch):
    import httpx
    seen = {}

    class R:
        status_code = 200

        def json(self):
            return {"output": "ok", "execution_id": EID, "audit_logged": True}

    def post(url, json, headers, **k):
        seen.update(url=url, json=json, headers=headers, follow=k.get("follow_redirects"))
        return R()

    monkeypatch.setattr(agent_chat, "_config", lambda: ("http://127.0.0.1:5678/webhook/governance-chat", "secret"))
    monkeypatch.setattr(httpx, "post", post)
    agent_chat.ask("Is seller S00025 risky?", "dash-1")
    assert seen["json"] == {"chatInput": "Is seller S00025 risky?", "sessionId": "dash-1"}
    assert seen["headers"] == {"X-Webhook-Key": "secret"} and "secret" not in seen["url"] and seen["follow"] is False


def test_ask_page_shows_answer_and_details(monkeypatch):
    import pandas as pd

    from dashboard.queries import loaders

    run = pd.DataFrame([{"agent": "risk_detection", "intent": "risk", "status": "success", "seller_id": "S00025",
                         "recommended_action": "monitor", "confidence": 0.82, "latency_ms": 4200,
                         "tools_used": ["seller_risk"], "evidence": ["seller:S00025"], "rationale": "r",
                         "findings": 1}])
    monkeypatch.setattr(loaders, "run", lambda name, params: run if name == "AGENT_RUN" else pd.DataFrame())
    monkeypatch.setattr(agent_chat, "ask", lambda q, sid: agent_chat.Reply("Seller S00025 is high risk.", EID, None,
                                                                         False, True))
    loaders._cached.clear()
    at = _ask_app()
    at.run()
    assert not at.exception and len(at.chat_input) == 1
    at.chat_input[0].set_value("Is seller S00025 risky?").run()
    assert not at.exception
    text = " ".join(m.value for m in at.markdown)
    assert "Seller S00025 is high risk." in text and "seller_risk" in text


def test_ask_page_shows_error_when_n8n_down(monkeypatch):
    def down(q, sid):
        raise agent_chat.AgentUnavailable("n8n did not answer. Is it running?")

    monkeypatch.setattr(agent_chat, "ask", down)
    at = _ask_app()
    at.run()
    at.chat_input[0].set_value("Is seller S00025 risky?").run()
    assert not at.exception and "n8n did not answer" in at.error[0].value
    assert at.session_state["ask_msgs"] == []  # a failed question is not kept as history
