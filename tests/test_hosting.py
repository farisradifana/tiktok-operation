"""Hosted-only pieces: Ask the agents question limits and the n8n bootstrap's credentials (no network, no n8n)."""
from __future__ import annotations

import json
import re
from pathlib import Path

import pandas as pd
import pytest
import yaml

from dashboard.queries import ask_limits as al
from dashboard.queries.db import DataUnavailable
from deploy import n8n_bootstrap as boot
from deploy import vps_env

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


ENV = {"GEMINI_API_KEY": "g-all", "GEMINI_API_KEY_3": "g-3", "GOV_API_KEY": "api",
       "GOV_WEBHOOK_KEY": "hook", "SUPABASE_DB_AGENT_URL": "postgres://secret",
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


def test_bootstrap_uses_the_agent_model_when_both_variables_are_set():
    env = {**ENV, "LLM_AGENT_KEY": "llm-secret", "LLM_AGENT_MODEL": "vendor/new-model"}
    wf, text = boot.workflow(env), json.dumps(boot.workflow(env))
    chat = [n for n in wf["nodes"] if ".lmChat" in n["type"]]
    assert len(chat) == 5 and {n["type"] for n in chat} == {"@n8n/n8n-nodes-langchain.lmChatOpenAi"}
    assert {n["parameters"]["model"]["value"] for n in chat} == {"vendor/new-model"}
    assert "models/gemini" not in text and text.count("model_id: 'vendor/new-model'") == 2 and "llm-secret" not in text
    creds = boot.credentials(env)
    assert {c["id"] for c in creds} == {v["id"] for n in wf["nodes"] for v in (n.get("credentials") or {}).values()}
    assert creds[0]["data"] == {"apiKey": "llm-secret", "url": "http://9router:20128/v1"}
    assert not {"LLM_AGENT_KEY", "LLM_AGENT_MODEL"} & set(boot.n8n_env(env, "/tmp/n8n-x"))
    # One variable alone keeps Gemini, and a name that could break out of a JavaScript string is refused.
    committed = json.loads(Path(boot.WORKFLOW).read_text(encoding="utf-8"))
    assert boot.workflow({**ENV, "LLM_AGENT_KEY": "x"}) == committed == boot.workflow(ENV)
    with pytest.raises(SystemExit):
        boot.workflow({**env, "LLM_AGENT_MODEL": "x'; evil()"})


def test_bootstrap_withholds_unneeded_secrets():
    env = boot.n8n_env(ENV, "/tmp/n8n-x")
    for name in ("SUPABASE_DB_AGENT_URL", "GOV_REVIEWER_KEY", "GOV_API_KEY", "GOV_WEBHOOK_KEY", "GEMINI_API_KEY"):
        assert name not in env
    assert len(env["N8N_ENCRYPTION_KEY"]) == 64 and env["N8N_BLOCK_ENV_ACCESS_IN_NODE"] == "true"
    assert env["N8N_LISTEN_ADDRESS"] == "127.0.0.1" and "WEBHOOK_URL" not in env  # nothing public reaches n8n


def test_bootstrap_skips_when_secrets_missing(monkeypatch, capsys):
    for v in boot.REQUIRED:
        monkeypatch.delenv(v, raising=False)
    boot.main()
    out = capsys.readouterr().out
    assert "missing: GEMINI_API_KEY" in out and "GOV_WEBHOOK_KEY" in out


def test_no_telegram_bot_in_the_hosted_setup():
    """The bot moved to another project (2026-12-29): no code here holds its token or forwards its webhook."""
    root = Path(__file__).resolve().parents[1]
    for rel in ("deploy/n8n_bootstrap.py", "deploy/start.sh", "Dockerfile"):
        assert "telegram" not in (root / rel).read_text(encoding="utf-8").lower(), rel


def test_vps_env_holds_what_the_server_needs_and_not_the_owner_url():
    full = {**dict.fromkeys(vps_env.REQUIRED, "value"), "SUPABASE_DB_URL": "postgres://owner", "GOV_WEBHOOK_KEY": "local"}
    values, missing = vps_env.build(full)
    assert missing == [] and "SUPABASE_DB_URL" not in values
    assert set(boot.REQUIRED) <= set(values)
    assert values["GOV_WEBHOOK_KEY"] != "local" and len(values["GOV_WEBHOOK_KEY"]) == 64
    assert vps_env.build({**full, "GOV_API_KEY": " "})[1] == ["GOV_API_KEY"]
    assert vps_env.coolify_text({"A": "1", "B": "2"}) == (
        "# coolify: literal buildtime=false\nA=1\n# coolify: literal buildtime=false\nB=2")


def test_n8n_prefers_ipv4():
    """9Router listens on IPv4 only, and n8n does not fall back from a refused IPv6 address (2026-12-31)."""
    assert boot.n8n_env({}, "/tmp/x")["NODEJS_PREFER_IPV4"] == "true"


def test_nothing_of_the_cloudflare_container_setup_is_left():
    """The site moved to the owner's VPS (2026-12-31)."""
    root = Path(__file__).resolve().parents[1]
    assert not (root / "cloudflare" / "wrangler.jsonc").exists()
    assert not (root / ".github" / "workflows" / "deploy.yml").exists()


def test_image_workflow_is_least_privilege_and_never_runs_for_pull_requests():
    root = Path(__file__).resolve().parents[1]
    wf = yaml.safe_load((root / ".github" / "workflows" / "image.yml").read_text(encoding="utf-8"))
    triggers = wf[True]  # YAML 1.1 reads the key "on" as true
    assert set(triggers) == {"push", "workflow_dispatch"} and triggers["push"]["branches"] == ["main"]
    job = wf["jobs"]["build"]
    assert wf["permissions"] == {} and job["permissions"] == {"contents": "read", "packages": "write"}
    assert job["if"] == "github.ref == 'refs/heads/main'"
    steps = job["steps"]
    assert all(re.fullmatch(r"[\w-]+/[\w-]+@[0-9a-f]{40}", step["uses"]) for step in steps if "uses" in step)
    # The only script is the smoke test, and it runs right before the only step that pushes.
    assert [step["run"] for step in steps if "run" in step] == ["bash .github/smoke-image.sh tiktok-operation:test"]
    assert "run" in steps[-2] and [bool(step.get("with", {}).get("push")) for step in steps].index(True) == len(steps) - 1
    build = steps[-1]["with"]
    image = "ghcr.io/farisradifana/tiktok-operation"
    assert build["tags"].splitlines() == [image + ":${{ github.sha }}", image + ":latest"]
    assert build["platforms"] == "linux/amd64"
    # Only the release job may write to the repository. It runs after the tested push and uses no third-party action.
    release = wf["jobs"]["release"]
    assert set(wf["jobs"]) == {"build", "release"} and release["needs"] == "build"
    assert release["permissions"] == {"contents": "write", "packages": "write"}
    pin, clean = release["steps"]
    assert set(pin) == set(clean) == {"name", "run"}
    assert "contents/deploy/coolify.Dockerfile" in pin["run"] and "-X DELETE" in clean["run"]
    assert "${{" not in pin["run"] + clean["run"]


def test_the_vps_only_runs_the_finished_image():
    """deploy/coolify.Dockerfile holds no build work, and changing it does not build a new image."""
    root = Path(__file__).resolve().parents[1]

    def instructions(path):
        text = re.sub(r"\\\n\s*", "", (root / path).read_text(encoding="utf-8"))
        return [line for line in text.splitlines() if line and not line.startswith("#")]
    thin = instructions("deploy/coolify.Dockerfile")
    assert len(thin) == 2 and re.fullmatch(r"FROM ghcr\.io/farisradifana/tiktok-operation:[0-9a-f]{40}", thin[0])
    assert thin[1].startswith("HEALTHCHECK ") and thin[1] in instructions("Dockerfile")
    wf = yaml.safe_load((root / ".github" / "workflows" / "image.yml").read_text(encoding="utf-8"))
    assert "deploy/coolify.Dockerfile" in wf[True]["push"]["paths-ignore"]
