"""Governance n8n workflow: complete, safe, without the Telegram bot, and the Code-node logic works.

The JavaScript of the Code nodes runs in Node.js (skipped if node is not installed) with stubs for
$json, $('node').item.json and $execution.
"""
from __future__ import annotations

import json
import shutil
import subprocess

import pytest

from src.n8n_build import build as b

ORIGINAL = json.loads(b.ORIGINAL.read_bytes()) if b.ORIGINAL.exists() else None
needs_original = pytest.mark.skipif(ORIGINAL is None, reason="original workflow not on this machine")


@pytest.fixture(scope="module")
def built():
    """The builder (for its names and constants) and the committed workflow export.

    The committed file is the source of truth: it is the newest workflow, exported from n8n after edits made there
    (user decision, 2026-12-13). The invariants below are checked on that export, not on a fresh build.
    """
    bd = b.Builder(ORIGINAL, "http://127.0.0.1:8800")
    return bd, json.loads(b.OUTPUT.read_text(encoding="utf-8"))


def _links(wf: dict) -> set[tuple]:
    """(source, target, kind, source_output, target_input) for every connection in the export."""
    out = set()
    for src, kinds in wf["connections"].items():
        for kind, outputs in kinds.items():
            for i, targets in enumerate(outputs or []):
                for t in targets or []:
                    out.add((src, t["node"], kind, i, t["index"]))
    return out


def _cred(c: dict) -> dict:
    """A credential reference as the builder writes it: n8n's export adds the credential's id, which is not a secret."""
    return {k: {"name": v["name"]} for k, v in c.items()}


@needs_original
def test_original_hash_is_the_recorded_one():
    assert b.sha256(b.ORIGINAL) == b.ORIGINAL_SHA256


def test_workflow_has_only_the_governance_nodes():
    """The Telegram bot moved to another project (user decision, 2026-12-29); the governance half is complete."""
    wf = json.loads(b.OUTPUT.read_text(encoding="utf-8"))
    assert "telegram" not in json.dumps(wf).lower() and "FICTIONAL" in wf["name"]
    names = [n["name"] for n in wf["nodes"]]
    ids = [n["id"] for n in wf["nodes"]]
    assert len(set(names)) == len(names) and len(set(ids)) == len(ids)
    tools = {f"{a['key']}_{t}" for a in b.AGENTS for t in a["tools"]}
    parts = {f"{a['key']} {p}" for a in b.AGENTS for p in ("Gemini Model", "Memory", "Output Parser")}
    core = {"Governance Webhook", "gov-normalize", "gov-intent", "gov-route", "gov-audit-payload", "gov-audit-error",
            "gov-help", "gov-audit-post", "gov-reply"}
    assert set(names) == tools | parts | core | {a["name"] for a in b.AGENTS}
    links = _links(wf)
    assert {x for s, d, *_ in links for x in (s, d)} == set(names)  # no loose node, no link to a missing one
    for link in [("Governance Webhook", "gov-normalize"), ("gov-normalize", "gov-intent"), ("gov-intent", "gov-route"),
                 ("gov-audit-payload", "gov-audit-post"), ("gov-audit-error", "gov-audit-post"),
                 ("gov-help", "gov-audit-post")]:
        assert (*link, "main", 0, 0) in links, link
    assert ("gov-route", "gov-help", "main", 5, 0) in links
    assert {("gov-audit-post", "gov-reply", "main", i, 0) for i in (0, 1)} <= links


@needs_original
def test_a_fresh_build_does_not_bring_the_telegram_bot_back():
    wf = b.Builder(ORIGINAL, "http://127.0.0.1:8800").build()
    exported = json.loads(b.OUTPUT.read_text(encoding="utf-8"))
    assert not [n["name"] for n in wf["nodes"] if "telegram" in n["type"].lower()]
    # The build still has the chat trigger that was removed in n8n; every other node is the same.
    assert {n["name"] for n in wf["nodes"]} - {"Governance Chat Trigger"} == {n["name"] for n in exported["nodes"]}


@needs_original
def test_tools_are_read_only_calls_to_the_local_api(built):
    bd, wf = built
    tools = [n for n in wf["nodes"] if n["type"] == "n8n-nodes-base.httpRequestTool"]
    assert len(tools) == sum(len(a["tools"]) for a in b.AGENTS)
    for t in tools:
        p = t["parameters"]
        assert p.get("method", "GET") == "GET"  # n8n's export leaves out the default method
        assert p["url"].startswith("={{ 'http://127.0.0.1:8800/")
        assert _cred(t["credentials"]) == b.API_CRED
        assert "audit" not in p["url"] and "reviews" not in p["url"]
    posts = [n for n in wf["nodes"] if n["type"] == "n8n-nodes-base.httpRequest" and n["name"].startswith("gov-")]
    assert [n["name"] for n in posts] == ["gov-audit-post"]
    assert posts[0]["parameters"]["url"] == "http://127.0.0.1:8800/audit/executions"


@needs_original
def test_each_agent_is_wired_completely(built):
    _, wf = built
    links = _links(wf)
    for i, a in enumerate(b.AGENTS):
        into = {(s, k) for s, d, k, *_ in links if d == a["name"]}
        kinds = [k for _, k in into]
        assert kinds.count("ai_languageModel") == 1 and kinds.count("ai_memory") == 1
        assert kinds.count("ai_outputParser") == 1 and kinds.count("ai_tool") == len(a["tools"])
        assert ("gov-route", a["name"], "main", i, 0) in links
        assert (a["name"], "gov-audit-payload", "main", 0, 0) in links
        assert (a["name"], "gov-audit-error", "main", 1, 0) in links
        node = next(n for n in wf["nodes"] if n["name"] == a["name"])
        assert node["onError"] == "continueErrorOutput"
        assert "human reviewer" in node["parameters"]["options"]["systemMessage"]
        assert "FICTIONAL" in node["parameters"]["options"]["systemMessage"]


@needs_original
def test_no_secrets_and_credentials_by_name_only(built):
    bd, wf = built
    text = json.dumps(wf)
    import re
    for pattern in (r"X-API-Key\"\s*:\s*\"\w", r"Bearer [A-Za-z0-9]", r"\bsk-[A-Za-z0-9]{16,}", r"eyJ[A-Za-z0-9_-]{10,}",
                    r"service_role", r"postgres(ql)?://", r"AIza[0-9A-Za-z_-]{20,}"):
        assert not re.search(pattern, text), pattern
    for n in wf["nodes"]:
        for cred in n.get("credentials", {}).values():
            assert set(cred) <= {"id", "name"}  # a reference only: never a key, token or password


@needs_original
def test_webhook_requires_auth_and_chat_is_not_public(built):
    _, wf = built
    hook = next(n for n in wf["nodes"] if n["name"] == "Governance Webhook")
    assert hook["parameters"]["authentication"] == "headerAuth" and _cred(hook["credentials"]) == b.WEBHOOK_CRED
    for chat in (n for n in wf["nodes"] if n["type"] == "@n8n/n8n-nodes-langchain.chatTrigger"):
        assert chat["parameters"].get("public") is not True  # the chat trigger was removed in n8n; if one returns, not public


# ----------------------------------------------------------------------------- Code-node JavaScript
NODE = shutil.which("node")
needs_node = pytest.mark.skipif(NODE is None, reason="node is not installed")
HARNESS = r"""
const input = JSON.parse(require('fs').readFileSync(0, 'utf8'));
const refs = input.refs || {};
const $ = (name) => { if (!(name in refs)) throw new Error('not executed: ' + name); return { item: { json: refs[name] }, first: () => ({ json: refs[name] }) }; };
const fn = new Function('$json', '$', '$execution', input.code);
process.stdout.write(JSON.stringify(fn(input.json, $, { id: '4242' }).json));
"""


def run_js(code: str, json_in: dict, refs: dict | None = None) -> dict:
    r = subprocess.run([NODE, "-e", HARNESS], input=json.dumps({"code": code, "json": json_in, "refs": refs or {}}),
                       capture_output=True, text=True, timeout=30, check=True)
    return json.loads(r.stdout)


@needs_node
def test_normalize_handles_chat_and_webhook_and_drops_headers():
    chat = run_js(b.JS_NORMALIZE, {"chatInput": "  investigate s00025\u0007 ", "sessionId": "abc<script>"})
    assert chat["chatInput"] == "investigate s00025" and chat["seller_id"] == "S00025"
    assert chat["channel"] == "chat" and chat["sessionId"] == "abcscript" and chat["valid"]
    hook = run_js(b.JS_NORMALIZE, {"headers": {"x-key": "secret"}, "body": {"chatInput": "x" * 2500}})
    assert hook["channel"] == "webhook" and not hook["valid"] and hook["sessionId"] == "gov-4242"
    assert "secret" not in json.dumps(hook)


@needs_node
@pytest.mark.parametrize("text,intent,route", [
    ("Investigate seller S00025", "investigation", 2),
    ("Why did misleading description violations increase last month?", "rca", 3),
    ("Generate the weekly report", "reporting", 4),
    ("What does the policy say about fake reviews?", "policy", 1),
    ("Which sellers have the highest risk score?", "risk", 0),
    ("S00031", "investigation", 2),
    ("hello there", "unknown", 5),
])
def test_intent_router(text, intent, route):
    n = run_js(b.JS_NORMALIZE, {"chatInput": text})
    out = run_js(b.JS_INTENT, n)
    assert (out["intent"], out["route"]) == (intent, route)


CTX = {"chatInput": "Investigate seller S00025", "sessionId": "s1", "channel": "chat", "seller_id": "S00025",
       "intent": "investigation", "agent": "investigation", "started_ms": 0}


def _audit_js():
    return b.JS_AUDIT.replace("__ACTIONS__", json.dumps(b.ACTIONS)).replace("__MODEL__", "models/test")


@needs_node
def test_audit_keeps_only_evidence_seen_in_tool_results():
    agent_out = {
        "output": {"answer": "Seller has repeated counterfeit violations.",
                   "findings": [{"type": "confirmed", "statement": "3 confirmed counterfeit violations",
                                 "evidence": ["violation:V000111", "violation:V999999"]},
                                {"type": "rumour", "statement": "ignored"}],
                   "recommendation": {"action": "fund_hold", "seller_id": "S00025", "rationale": "repeat offender"},
                   "confidence": 0.81234, "limitations": ["synthetic data"], "evidence": ["risk_score:S00025"]},
        "intermediateSteps": [{"action": {"tool": "investigation_seller_profile"},
                               "observation": "{\"evidence\": [\"violation:V000111\", \"risk_score:S00025\"]}"}],
    }
    out = run_js(_audit_js(), agent_out, {"gov-intent": CTX})
    p = out["payload"]
    assert p["findings"] == [{"finding_type": "confirmed", "statement": "3 confirmed counterfeit violations",
                              "evidence": ["violation:V000111"]}]
    assert set(p["evidence"]) == {"risk_score:S00025", "violation:V000111"}
    assert p["recommended_action"] == "fund_hold" and p["confidence"] == 0.812
    assert p["tools_used"] == ["investigation_seller_profile"] and p["model_id"] == "models/test"
    assert any("removed" in line for line in out["reply"].split("\n"))


@needs_node
def test_audit_without_tool_calls_cannot_recommend_enforcement():
    out = run_js(_audit_js(), {"output": {"answer": "Ban them.", "findings": [],
                                          "recommendation": {"action": "permanent_ban", "rationale": "x"},
                                          "confidence": 0.99, "limitations": [], "evidence": []},
                               "intermediateSteps": []}, {"gov-intent": CTX})
    assert out["payload"]["recommended_action"] == "none"
    assert "no data tools" in out["reply"]


@needs_node
@pytest.mark.parametrize("item", [CTX, {"output": {"answer": " ", "recommendation": {"action": "permanent_ban"}},
                                        "intermediateSteps": [{"action": {"tool": "t"}, "observation": "{}"}]}])
def test_audit_logs_a_missing_answer_as_an_error(item):
    """At the step limit n8n hands the agent's input item to this branch (seen live on 2026-12-31)."""
    out = run_js(_audit_js(), item, {"gov-intent": CTX})
    p = out["payload"]
    assert p["status"] == "error" and "step limit" in p["error_message"] and p["recommended_action"] == "none"
    assert "stopped before it reached an answer" in out["reply"] and p["response_text"] == out["reply"]


def test_the_export_matches_the_builder(built):
    """The export is edited by hand, so its agent settings and audit code must stay equal to build.py."""
    nodes = {n["name"]: n["parameters"] for n in built[1]["nodes"]}
    for a in b.AGENTS:
        options = nodes[a["name"]]["options"]
        assert options["maxIterations"] == a["iterations"]
        assert options["systemMessage"] == a["role"].strip() + "\n\n" + b.COMMON_RULES
    model = nodes["policy Gemini Model"]["modelName"]
    assert nodes["gov-audit-payload"]["jsCode"] == _audit_js().replace("models/test", model)


@needs_node
def test_audit_rejects_unknown_actions_and_bad_seller_ids():
    out = run_js(_audit_js(), {"output": {"answer": "a", "findings": [], "evidence": [], "limitations": [],
                                          "recommendation": {"action": "delete_account", "seller_id": "S1; drop",
                                                             "rationale": "x"}, "confidence": 7},
                               "intermediateSteps": [{"action": {"tool": "t"}, "observation": "{}"}]},
                 {"gov-intent": CTX})
    p = out["payload"]
    assert p["recommended_action"] == "none" and p["seller_id"] == "S00025" and p["confidence"] is None


@needs_node
def test_error_branch_and_reply():
    err = run_js(b.JS_AUDIT_ERROR.replace("__MODEL__", "m"), {"error": {"message": "boom\n" + "x" * 900}},
                 {"gov-intent": CTX})
    assert err["payload"]["status"] == "error" and len(err["payload"]["error_message"]) == 300
    assert err["payload"]["recommended_action"] == "none"
    ok = run_js(b.JS_REPLY, {"execution_id": "e1", "requires_review": True, "review_id": 7},
                {"gov-audit-payload": {"reply": "answer"}})
    assert "review #7" in ok["output"] and "No enforcement action" in ok["output"] and ok["audit_logged"]
    failed = run_js(b.JS_REPLY, {"error": "connection refused"}, {"gov-audit-error": {"reply": "sorry"}})
    assert failed["audit_logged"] is False and "NOT queued" in failed["output"]


@needs_node
def test_help_logs_invalid_input_as_blocked():
    out = run_js(b.JS_HELP, {**CTX, "chatInput": "", "intent": "invalid", "seller_id": None})
    assert out["payload"]["status"] == "blocked" and out["payload"]["input_text"] == "(empty)"
    assert out["payload"]["agent"] == "router"
