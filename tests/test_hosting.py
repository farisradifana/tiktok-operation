"""Hosted-only pieces: Ask the agents question limits and the n8n bootstrap's credentials (no network, no n8n)."""
from __future__ import annotations

import json
from pathlib import Path

import pandas as pd
import pytest

from dashboard.queries import ask_limits as al
from dashboard.queries.db import DataUnavailable
from deploy import n8n_bootstrap as boot

ON = al.Limits(enabled=True, per_visitor_hour=2, per_day=3)


def counter(n):
    def query(sql_text, params):
        assert params == {"prefix": "dash-%"}
        assert "ai_agent_executions" in sql_text and "channel = 'webhook'" in sql_text
        return pd.DataFrame({"n": [n]})
    return query


def test_limits_off_unless_enabled(monkeypatch):
    monkeypatch.delenv("ASK_RATE_LIMIT", raising=False)
    assert al.limits().enabled is False
    al.check({}, lambda *_: pytest.fail("must not query when off"))  # no limit, no query


def test_limits_read_env(monkeypatch):
    monkeypatch.setenv("ASK_RATE_LIMIT", "1")
    monkeypatch.setenv("ASK_LIMIT_PER_VISITOR_HOUR", "7")
    monkeypatch.setenv("ASK_LIMIT_PER_DAY", "bad")
    assert al.limits() == al.Limits(True, 7, 100)


def test_visitor_limit_per_hour():
    w = al.VisitorWindow()
    w.take("a", 2, now=1000)
    w.take("a", 2, now=1001)
    with pytest.raises(al.LimitReached, match="2 questions"):
        w.take("a", 2, now=1002)
    w.take("b", 2, now=1002)  # another visitor is not affected
    w.take("a", 2, now=1000 + al.HOUR_S + 1)  # the oldest question left the window


def test_site_cap_blocks_everyone():
    with pytest.raises(al.LimitReached, match="daily question limit"):
        al.check({"Cf-Connecting-Ip": "203.0.113.9"}, counter(3), ON, al.VisitorWindow())


def test_check_counts_visitor_and_fails_closed():
    w = al.VisitorWindow()
    h = {"Cf-Connecting-Ip": "203.0.113.9"}
    al.check(h, counter(0), ON, w)
    al.check(h, counter(1), ON, w)
    with pytest.raises(al.LimitReached, match="last hour"):
        al.check(h, counter(2), ON, w)

    def broken(*_):
        raise DataUnavailable("query failed")
    with pytest.raises(al.LimitReached, match="could not be checked"):
        al.check({"Cf-Connecting-Ip": "198.51.100.1"}, broken, ON, al.VisitorWindow())


def test_visitor_key_hashes_ip():
    k = al.visitor_key({"Cf-Connecting-Ip": "203.0.113.9"})
    assert len(k) == 16 and "203" not in k
    assert al.visitor_key({}) == al.visitor_key(None) == "unknown"


ENV = {"N8N_ENCRYPTION_KEY": "enc", "GEMINI_API_KEY": "g-all", "GEMINI_API_KEY_3": "g-3", "GOV_API_KEY": "api",
       "GOV_WEBHOOK_KEY": "hook", "TELEGRAM_BOT_TOKEN": "1:tg", "SUPABASE_DB_AGENT_URL": "postgres://secret",
       "GOV_REVIEWER_KEY": "reviewer", "PATH": "/usr/bin"}


def test_bootstrap_credentials_match_workflow():
    creds = boot.credentials(ENV)
    by_id = {c["id"]: c for c in creds}
    wf = json.loads(Path(boot.WORKFLOW).read_text(encoding="utf-8"))
    used = {v["id"]: (v["name"], t) for n in wf["nodes"] for t, v in (n.get("credentials") or {}).items()}
    assert set(by_id) == set(used)
    for cid, (name, ctype) in used.items():
        assert by_id[cid]["name"] == name and by_id[cid]["type"] == ctype
    assert by_id["J3znJPn3Krzbf6B7"]["data"]["apiKey"] == "g-3"  # Gemini 3 override
    assert by_id["257EOPZ1ysIKLuR3"]["data"]["apiKey"] == "g-all"  # fallback
    assert by_id["wBwcBdMKqSxUhYgF"]["data"] == {"name": "X-API-Key", "value": "api"}
    assert by_id["CQ972FfLgJp8liNl"]["data"] == {"name": "X-Webhook-Key", "value": "hook"}


def test_bootstrap_withholds_unneeded_secrets():
    env = boot.n8n_env(ENV, "/tmp/n8n-x")
    for name in ("SUPABASE_DB_AGENT_URL", "GOV_REVIEWER_KEY", "GOV_API_KEY", "GOV_WEBHOOK_KEY", "TELEGRAM_BOT_TOKEN",
                 "GEMINI_API_KEY"):
        assert name not in env
    assert env["N8N_ENCRYPTION_KEY"] == "enc" and env["N8N_BLOCK_ENV_ACCESS_IN_NODE"] == "true"
    assert env["WEBHOOK_URL"] == "https://tiktok-operation.farisradifana.my.id/"


def test_bootstrap_skips_when_secrets_missing(monkeypatch, capsys):
    for v in boot.REQUIRED:
        monkeypatch.delenv(v, raising=False)
    boot.main()
    out = capsys.readouterr().out
    assert "missing: N8N_ENCRYPTION_KEY" in out and "TELEGRAM_BOT_TOKEN" in out


class _Resp:
    def __init__(self, body: dict):
        self._body = json.dumps(body).encode("utf-8")

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def read(self):
        return self._body


def test_telegram_status_reports_webhook_without_token(monkeypatch):
    token = "123456:SECRET-TOKEN"
    origin = "https://example.test"
    url = f"{origin}/webhook/{boot.TELEGRAM_WEBHOOK_ID}/webhook"

    def fake(req_url, timeout):
        if req_url.endswith("getMe"):
            return _Resp({"ok": True})
        return _Resp({"ok": True, "result": {"url": url, "pending_update_count": 2,
                                             "last_error_message": "Wrong response from the webhook: 503"}})

    monkeypatch.setattr(boot.urllib.request, "urlopen", fake)
    line = boot.telegram_status(token, origin)
    assert "points here" in line and "pending=2" in line and "503" in line
    assert token not in line

    def broken(req_url, timeout):
        raise OSError(f"cannot reach {req_url}")

    monkeypatch.setattr(boot.urllib.request, "urlopen", broken)
    line = boot.telegram_status(token, origin)
    assert line.startswith("telegram check failed") and token not in line


def test_worker_typing_rules_match_the_telegram_workflow():
    """The Worker shows "typing…" only where n8n answers: its chat list and bot username equal the workflow's."""
    import re

    worker = (Path(__file__).resolve().parents[1] / "cloudflare" / "src" / "index.ts").read_text(encoding="utf-8")
    wf = json.loads((Path(__file__).resolve().parents[1] / "n8n" / "tiktok-governance-intelligence.workflow.json")
                    .read_text(encoding="utf-8"))
    nodes = {n["name"]: n for n in wf["nodes"]}
    chat_ids = re.search(r'const TELEGRAM_CHAT_IDS = "([^"]+)";', worker).group(1)
    username = re.search(r'const TELEGRAM_BOT_USERNAME = "([^"]+)";', worker).group(1)
    assert chat_ids == nodes["Telegram Trigger"]["parameters"]["additionalFields"]["chatIds"]
    assert nodes["Telegram Trigger"]["parameters"]["updates"] == ["message"]
    addressed = next(c["leftValue"] for c in nodes["allowed"]["parameters"]["conditions"]["conditions"]
                     if c["id"] == "c-addressed")
    assert f"@{username}(?![A-Za-z0-9_])" in addressed and f"=== '{username}'" in addressed
    # The token is only ever sent to Telegram, never logged.
    assert "console" not in worker.split("async function sendTyping", 1)[1].split("\n}\n", 1)[0].replace(
        "console.warn(`telegram typing failed: HTTP ${response.status}`)", "").replace(
        'console.warn(`telegram typing failed: ${error instanceof Error ? error.name : "error"}`)', "")
