#!/bin/sh
# Container entrypoint. The Governance API (127.0.0.1:8800) and n8n (127.0.0.1:5678) stay on loopback:
# only the dashboard in this container calls them. Streamlit (8501) listens on all interfaces, reachable only through
# the Worker.
set -eu

for v in SUPABASE_DB_READONLY_URL SUPABASE_DB_AGENT_URL GOV_API_KEY GOV_REVIEWER_KEY GOV_WEBHOOK_KEY \
         N8N_ENCRYPTION_KEY GEMINI_API_KEY; do
  eval "val=\${$v:-}"
  if [ -n "$val" ]; then echo "start: $v is set"; else echo "start: $v is NOT set" >&2; fi
done
unset val

export API_HOST=127.0.0.1 API_PORT=8800 GOV_API_URL=http://127.0.0.1:8800

if [ -n "${GOV_API_KEY:-}" ] && [ -n "${GOV_REVIEWER_KEY:-}" ] && [ -n "${SUPABASE_DB_AGENT_URL:-}" ]; then
  python -W ignore -m src.api &
else
  echo "Governance API not started: GOV_API_KEY, GOV_REVIEWER_KEY or SUPABASE_DB_AGENT_URL is not set." >&2
fi

# n8n (Ask the agents): imports its credentials and the workflow, then starts on port 5678.
# It receives only the variables it needs (deploy/n8n_bootstrap.py). Missing secrets leave it off; the dashboard
# still runs and Ask the agents says the agents are unavailable.
python -W ignore deploy/n8n_bootstrap.py &

# Ask the agents spends the owner's Gemini quota: limit questions per visitor and per day (dashboard/queries/ask_limits.py).
export ASK_RATE_LIMIT=1

# The durable_object container runtime always sends "Host: container", so the WebSocket Origin never matches the Host.
# Allow only the public dashboard origin instead of turning CORS protection off.
exec python -m streamlit run dashboard/app.py \
  --server.address=0.0.0.0 --server.port=8501 --server.headless=true \
  --browser.gatherUsageStats=false \
  --server.corsAllowedOrigins="${PUBLIC_ORIGIN:-https://tiktok-operation.farisradifana.my.id}"
