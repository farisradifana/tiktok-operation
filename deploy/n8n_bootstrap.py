"""Start n8n inside the hosted container with the governance workflow published (fictional simulation).

Run by deploy/start.sh in the background. Each container start begins with an empty n8n database, so this script:
1. writes the workflow's credentials from environment variables to a private temporary file, imports them
   (n8n encrypts them with N8N_ENCRYPTION_KEY, a new random key at each start) and deletes the file;
2. imports n8n/tiktok-governance-intelligence.workflow.json and publishes it. With LLM_AGENT_KEY and LLM_AGENT_MODEL
   set, the agents use that model through an OpenAI-compatible service (9Router) instead of Gemini;
3. replaces itself with `n8n start`.

n8n gets a minimal environment: never the database URLs, the reviewer key or any variable it does not need.
Credential values never appear in logs. Credential ids match the ones the workflow JSON refers to.
"""
from __future__ import annotations

import json
import os
import re
import secrets
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
WORKFLOW = ROOT / "n8n" / "tiktok-governance-intelligence.workflow.json"
GEMINI_HOST = "https://generativelanguage.googleapis.com"
CLI_TIMEOUT_S = 180

# credential id -> (name, type, builder of its data from the environment)
GEMINI = {
    "257EOPZ1ysIKLuR3": ("Gemini 1", "GEMINI_API_KEY_1"),
    "5jytPE7Cg0vNFZCF": ("Gemini 2", "GEMINI_API_KEY_2"),
    "J3znJPn3Krzbf6B7": ("Gemini 3", "GEMINI_API_KEY_3"),
    "tSxc3gnZN0gBOcVj": ("Gemini 4", "GEMINI_API_KEY_4"),
    "7hF2PAEqAZsGYE3E": ("Gemini 5", "GEMINI_API_KEY_5"),
}
REQUIRED = ("GEMINI_API_KEY", "GOV_API_KEY", "GOV_WEBHOOK_KEY")  # GEMINI_API_KEY only without the LLM_AGENT variables
LLM_CREDENTIAL = {"id": "LLMAgent00000001", "name": "LLM Agent"}
LLM_BASE_URL = "http://9router:20128/v1"  # 9Router on the VPS, over Docker's private network
MODEL_NAME = re.compile(r"[\w./:@+ -]{1,120}")  # it goes into JavaScript strings, so no quotes or backslashes
# Passed to n8n as they are, when set. Everything else is withheld.
PASS_THROUGH = ("PATH", "HOME", "LANG", "TZ")


def log(msg: str) -> None:
    print(f"n8n-bootstrap: {msg}", flush=True)


def llm_agent(env: dict[str, str]) -> bool:
    """True when the agents use LLM_AGENT_MODEL. Setting only one of the two variables changes nothing."""
    return bool(env.get("LLM_AGENT_KEY") and env.get("LLM_AGENT_MODEL"))


def workflow(env: dict[str, str]) -> dict:
    """The workflow to import: as committed (Gemini), or with its chat models replaced by LLM_AGENT_MODEL."""
    wf = json.loads(WORKFLOW.read_text(encoding="utf-8"))
    if not llm_agent(env):
        return wf
    model = env["LLM_AGENT_MODEL"].strip()
    if not MODEL_NAME.fullmatch(model):
        raise SystemExit("LLM_AGENT_MODEL is not a valid model name")
    chat = [n for n in wf["nodes"] if n["type"].endswith(".lmChatGoogleGemini")]
    old = {n["parameters"]["modelName"] for n in chat}
    for n in chat:
        n.update(type="@n8n/n8n-nodes-langchain.lmChatOpenAi", typeVersion=1.3, credentials={"openAiApi": LLM_CREDENTIAL},
                 parameters={"model": {"__rl": True, "mode": "id", "value": model}, "responsesApiEnabled": False,
                             "options": {}})
    for n in wf["nodes"]:  # the audit record names the model that answered
        if "jsCode" in n["parameters"]:
            for name in old:
                n["parameters"]["jsCode"] = n["parameters"]["jsCode"].replace(f"'{name}'", f"'{model}'")
    return wf


def credentials(env: dict[str, str]) -> list[dict]:
    """The workflow's credentials, built from env. Per-agent Gemini keys fall back to GEMINI_API_KEY."""
    creds = [{**LLM_CREDENTIAL, "type": "openAiApi",
              "data": {"apiKey": env["LLM_AGENT_KEY"].strip(), "url": env.get("LLM_AGENT_BASE_URL") or LLM_BASE_URL}}
             ] if llm_agent(env) else [{"id": cid, "name": name, "type": "googlePalmApi",
              "data": {"host": GEMINI_HOST, "apiKey": env.get(var) or env["GEMINI_API_KEY"]}}
             for cid, (name, var) in GEMINI.items()]
    creds += [
        {"id": "wBwcBdMKqSxUhYgF", "name": "Governance API", "type": "httpHeaderAuth",
         "data": {"name": "X-API-Key", "value": env["GOV_API_KEY"]}},
        {"id": "CQ972FfLgJp8liNl", "name": "Governance Webhook Key", "type": "httpHeaderAuth",
         "data": {"name": "X-Webhook-Key", "value": env["GOV_WEBHOOK_KEY"]}},
    ]
    return creds


def n8n_env(env: dict[str, str], user_folder: str) -> dict[str, str]:
    out = {k: env[k] for k in PASS_THROUGH if env.get(k)}
    out.update({
        "N8N_USER_FOLDER": user_folder,
        "N8N_ENCRYPTION_KEY": secrets.token_hex(32),  # the n8n database lives only as long as this process
        "N8N_PORT": "5678",
        "N8N_LISTEN_ADDRESS": "127.0.0.1",  # only the dashboard in this container calls n8n
        "N8N_PROTOCOL": "http",
        "NODEJS_PREFER_IPV4": "true",  # Docker lists 9router's IPv6 address first, but 9Router listens on IPv4 only
        "GENERIC_TIMEZONE": env.get("TZ", "Asia/Jakarta"),
        "N8N_DIAGNOSTICS_ENABLED": "false",
        "N8N_VERSION_NOTIFICATIONS_ENABLED": "false",
        "N8N_TEMPLATES_ENABLED": "false",
        "N8N_PERSONALIZATION_ENABLED": "false",
        "N8N_BLOCK_ENV_ACCESS_IN_NODE": "true",
        "N8N_ENFORCE_SETTINGS_FILE_PERMISSIONS": "true",
        "EXECUTIONS_DATA_PRUNE": "true",
        "EXECUTIONS_DATA_MAX_AGE": "24",
        "N8N_LOG_LEVEL": "warn",
    })
    return out


def run(n8n: str, args: list[str], env: dict[str, str]) -> None:
    """Run one n8n CLI command. Its output is not echoed (it can name credentials); only the exit status is."""
    r = subprocess.run([n8n, *args], env=env, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True,
                       timeout=CLI_TIMEOUT_S, check=False)
    if r.returncode != 0:
        tail = " | ".join(line for line in r.stdout.strip().splitlines()[-3:] if "key" not in line.lower())
        raise SystemExit(f"`n8n {args[0]}` failed with exit code {r.returncode}: {tail[:400]}")
    log(f"`n8n {args[0]}` ok")


def main() -> None:
    env = dict(os.environ)
    missing = [v for v in REQUIRED if not env.get(v) and not (v == "GEMINI_API_KEY" and llm_agent(env))]
    if missing:
        log("not started; missing: " + ", ".join(missing))  # names only, never values
        return
    n8n = shutil.which("n8n")
    if not n8n:
        log("not started; the n8n command is not installed")
        return
    wf = workflow(env)
    log("the agents use " + ("LLM_AGENT_MODEL" if llm_agent(env) else "Gemini"))
    user_folder = tempfile.mkdtemp(prefix="n8n-")
    wf_path = Path(user_folder) / "workflow.json"
    wf_path.write_text(json.dumps(wf), encoding="utf-8")
    child_env = n8n_env(env, user_folder)

    fd, cred_path = tempfile.mkstemp(prefix="creds-", suffix=".json")  # mode 0600
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            json.dump(credentials(env), fh)
        run(n8n, ["import:credentials", f"--input={cred_path}"], child_env)
    finally:
        os.unlink(cred_path)
    run(n8n, ["import:workflow", f"--input={wf_path}"], child_env)
    run(n8n, ["publish:workflow", f"--id={wf['id']}"], child_env)
    log("starting n8n on port 5678")
    os.execve(n8n, [n8n, "start"], child_env)


if __name__ == "__main__":
    try:
        main()
    except (SystemExit, subprocess.TimeoutExpired, OSError) as exc:
        log(f"failed: {exc}")
        sys.exit(1)
