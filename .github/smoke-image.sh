#!/usr/bin/env bash
# Starts the built image with the VPS's limits and made-up keys, and checks the dashboard, the Governance API and n8n.
# It also sends one question through the workflow, once per model route. The model service must refuse the fake key: that
# proves n8n could load and run the agent nodes. Usage: .github/smoke-image.sh IMAGE
set -euo pipefail

image=$1
name=smoke
key() { openssl rand -hex 32; }
trap 'docker rm -f "$name" >/dev/null 2>&1 || true' EXIT

docker image inspect "$image" --format 'image size: {{.Size}} bytes'

# smoke EXPECTED_ERROR [docker run options]
smoke() {
expected=$1; shift
docker run -d --name "$name" --memory 1536m --memory-swap 2560m --cpus 1 \
  -e GEMINI_API_KEY=not-a-real-key -e GOV_API_KEY="$(key)" -e GOV_REVIEWER_KEY="$(key)" -e GOV_WEBHOOK_KEY="$(key)" \
  -e SUPABASE_DB_AGENT_URL=postgresql://nobody@127.0.0.1:1/none \
  -e SUPABASE_DB_READONLY_URL=postgresql://nobody@127.0.0.1:1/none \
  "$@" "$image" >/dev/null

# Stands in for 9Router: refuses every request and repeats the model name it was asked for.
docker exec -d "$name" python -c '
import http.server, json
class Stub(http.server.BaseHTTPRequestHandler):
    def do_POST(self):
        model = json.loads(self.rfile.read(int(self.headers["Content-Length"])))["model"]
        body = json.dumps({"error": {"message": "stub refused " + model}}).encode()
        self.send_response(401); self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body))); self.end_headers(); self.wfile.write(body)
http.server.HTTPServer(("127.0.0.1", 9099), Stub).serve_forever()'

if docker exec -i -e EXPECTED="$expected" "$name" python - <<'PY'
import glob
import json
import os
import sqlite3
import sys
import time
import urllib.error
import urllib.request


def call(url, data=None, headers=None, timeout=10):
    req = urllib.request.Request(url, data=data, headers=headers or {})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return r.status
    except urllib.error.HTTPError as e:
        return e.code
    except OSError:
        return 0


start, deadline = time.time(), time.time() + 300
for label, url in (("dashboard", "http://127.0.0.1:8501/_stcore/health"), ("api", "http://127.0.0.1:8800/health"),
                   ("n8n", "http://127.0.0.1:5678/healthz/readiness")):
    while (status := call(url)) == 0 or status >= 500:
        if time.time() > deadline:
            sys.exit(f"{label} did not start (last status {status})")
        time.sleep(3)
    print(f"{label}: {status} after {time.time() - start:.0f} s", flush=True)
    if status != 200 and label != "api":
        sys.exit(f"{label} answered {status}")

hook = "http://127.0.0.1:5678/webhook/governance-chat"
body = json.dumps({"chatInput": "Which policy covers late dispatch?", "sessionId": "dash-smoke"}).encode()
head = {"Content-Type": "application/json"}
while (status := call(hook, body, {**head, "X-Webhook-Key": "wrong"})) == 404 and time.time() < deadline:
    time.sleep(3)  # n8n is up but has not activated the workflow yet
print("webhook with a wrong key:", status, flush=True)
if status != 403:
    sys.exit("the webhook must refuse a wrong key with 403")
print("webhook with the right key:", call(hook, body, {**head, "X-Webhook-Key": os.environ["GOV_WEBHOOK_KEY"]}, 120))

time.sleep(5)  # n8n saves the execution just after it answers
db = sqlite3.connect(f"file:{glob.glob('/tmp/n8n-*/.n8n/database.sqlite')[0]}?mode=ro", uri=True)
data = " ".join(row[0] for row in db.execute("select data from execution_data"))
if "Cannot find module" in data or "MODULE_NOT_FOUND" in data:
    sys.exit("n8n misses a module")
if os.environ["EXPECTED"] not in data:
    sys.exit("the question did not reach the model; execution data: " + data[-3000:])
print("the workflow ran up to the model, which refused the fake key:", os.environ["EXPECTED"])
PY
then result=0; else result=1; fi

docker stats --no-stream --format 'memory {{.MemUsage}}, cpu {{.CPUPerc}}' "$name"
if docker logs "$name" 2>&1 | grep -E 'Cannot find module|MODULE_NOT_FOUND'; then result=1; fi
if [ "$result" -ne 0 ]; then docker logs --tail 80 "$name" 2>&1; fi
docker rm -f "$name" >/dev/null
return "$result"
}

echo "== agents on Gemini"
smoke "API key not valid"
echo "== agents on LLM_AGENT_MODEL"
smoke "stub refused vendor/smoke-model" -e LLM_AGENT_KEY=not-a-real-key -e LLM_AGENT_MODEL=vendor/smoke-model \
  -e LLM_AGENT_BASE_URL=http://localhost:9099/v1
