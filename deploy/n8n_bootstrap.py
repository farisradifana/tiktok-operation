"""Start n8n inside the hosted container with the governance workflow published (fictional simulation).

Run by deploy/start.sh in the background. Each container start begins with an empty n8n database, so this script:
1. writes the workflow's credentials from environment variables to a private temporary file, imports them
   (n8n encrypts them with N8N_ENCRYPTION_KEY) and deletes the file;
2. imports n8n/tiktok-governance-intelligence.workflow.json and publishes it;
3. replaces itself with `n8n start`.

n8n gets a minimal environment: never the database URLs, the reviewer key or any variable it does not need.
Credential values never appear in logs. Credential ids match the ones the workflow JSON refers to.
"""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
WORKFLOW = ROOT / "n8n" / "tiktok-governance-intelligence.workflow.json"
GEMINI_HOST = "https://generativelanguage.googleapis.com"
CLI_TIMEOUT_S = 180
TELEGRAM_CHECK_DELAY_S = 90
TELEGRAM_WEBHOOK_ID = "62b953ec-e867-436b-a010-ea0a0aa40127"

# credential id -> (name, type, builder of its data from the environment)
GEMINI = {
    "257EOPZ1ysIKLuR3": ("Gemini 1", "GEMINI_API_KEY_1"),
    "5jytPE7Cg0vNFZCF": ("Gemini 2", "GEMINI_API_KEY_2"),
    "J3znJPn3Krzbf6B7": ("Gemini 3", "GEMINI_API_KEY_3"),
    "tSxc3gnZN0gBOcVj": ("Gemini 4", "GEMINI_API_KEY_4"),
    "7hF2PAEqAZsGYE3E": ("Gemini 5", "GEMINI_API_KEY_5"),
    "r7vX8Pw2oUJ37cyn": ("Gemini Telegram", "GEMINI_API_KEY_TELEGRAM"),
}
REQUIRED = ("N8N_ENCRYPTION_KEY", "GEMINI_API_KEY", "GOV_API_KEY", "GOV_WEBHOOK_KEY", "TELEGRAM_BOT_TOKEN")
# Passed to n8n as they are, when set. Everything else is withheld.
PASS_THROUGH = ("PATH", "HOME", "LANG", "TZ", "N8N_ENCRYPTION_KEY")


def log(msg: str) -> None:
    print(f"n8n-bootstrap: {msg}", flush=True)


def credentials(env: dict[str, str]) -> list[dict]:
    """The workflow's credentials, built from env. Per-agent Gemini keys fall back to GEMINI_API_KEY."""
    creds = [{"id": cid, "name": name, "type": "googlePalmApi",
              "data": {"host": GEMINI_HOST, "apiKey": env.get(var) or env["GEMINI_API_KEY"]}}
             for cid, (name, var) in GEMINI.items()]
    creds += [
        {"id": "wBwcBdMKqSxUhYgF", "name": "Governance API", "type": "httpHeaderAuth",
         "data": {"name": "X-API-Key", "value": env["GOV_API_KEY"]}},
        {"id": "CQ972FfLgJp8liNl", "name": "Governance Webhook Key", "type": "httpHeaderAuth",
         "data": {"name": "X-Webhook-Key", "value": env["GOV_WEBHOOK_KEY"]}},
        {"id": "ALU4gDkPNKzdNAK5", "name": "Telegram", "type": "telegramApi",
         "data": {"accessToken": env["TELEGRAM_BOT_TOKEN"], "baseUrl": "https://api.telegram.org"}},
    ]
    return creds


def n8n_env(env: dict[str, str], user_folder: str) -> dict[str, str]:
    out = {k: env[k] for k in PASS_THROUGH if env.get(k)}
    out.update({
        "N8N_USER_FOLDER": user_folder,
        "N8N_PORT": "5678",
        "N8N_LISTEN_ADDRESS": "0.0.0.0",  # reachable by the Worker's Durable Object; it forwards only the Telegram path
        "N8N_PROTOCOL": "http",
        "WEBHOOK_URL": env.get("PUBLIC_ORIGIN", "https://tiktok-operation.farisradifana.my.id").rstrip("/") + "/",
        "N8N_PROXY_HOPS": "1",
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


def telegram_status(token: str, origin: str) -> str:
    """One line on the bot's webhook as Telegram sees it. Never contains the token."""
    def call(method: str) -> dict:
        with urllib.request.urlopen(f"https://api.telegram.org/bot{token}/{method}", timeout=15) as r:
            return json.loads(r.read().decode("utf-8"))
    try:
        me = call("getMe")
        info = call("getWebhookInfo").get("result") or {}
    except Exception as exc:  # report the type and HTTP status only; the URL holds the token
        return f"telegram check failed: {type(exc).__name__} {getattr(exc, 'code', '')}".strip()
    expected = f"{origin.rstrip('/')}/webhook/{TELEGRAM_WEBHOOK_ID}/webhook"
    url = info.get("url") or ""
    where = "points here" if url == expected else ("not set" if not url else "points elsewhere")
    return (f"telegram bot ok={me.get('ok')}; webhook {where}; pending={info.get('pending_update_count')}; "
            f"last_error={info.get('last_error_message') or 'none'}")


def check_telegram_later(env: dict[str, str]) -> None:
    """Fork a child that logs the bot's webhook status once n8n has had time to register it."""
    if os.fork() != 0:
        return
    try:
        time.sleep(TELEGRAM_CHECK_DELAY_S)
        log(telegram_status(env["TELEGRAM_BOT_TOKEN"],
                            env.get("PUBLIC_ORIGIN", "https://tiktok-operation.farisradifana.my.id")))
    finally:
        os._exit(0)


def main() -> None:
    env = dict(os.environ)
    missing = [v for v in REQUIRED if not env.get(v)]
    if missing:
        log("not started; missing: " + ", ".join(missing))  # names only, never values
        return
    n8n = shutil.which("n8n")
    if not n8n:
        log("not started; the n8n command is not installed")
        return
    workflow_id = json.loads(WORKFLOW.read_text(encoding="utf-8"))["id"]
    user_folder = tempfile.mkdtemp(prefix="n8n-")
    child_env = n8n_env(env, user_folder)

    fd, cred_path = tempfile.mkstemp(prefix="creds-", suffix=".json")  # mode 0600
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            json.dump(credentials(env), fh)
        run(n8n, ["import:credentials", f"--input={cred_path}"], child_env)
    finally:
        os.unlink(cred_path)
    run(n8n, ["import:workflow", f"--input={WORKFLOW}"], child_env)
    run(n8n, ["publish:workflow", f"--id={workflow_id}"], child_env)
    log("starting n8n on port 5678")
    check_telegram_later(env)
    os.execve(n8n, [n8n, "start"], child_env)


if __name__ == "__main__":
    try:
        main()
    except (SystemExit, subprocess.TimeoutExpired, OSError) as exc:
        log(f"failed: {exc}")
        sys.exit(1)
