#!/bin/sh
# Container entrypoint. The Governance API (127.0.0.1:8800) and n8n (127.0.0.1:5678) stay on loopback:
# only the dashboard in this container calls them. Streamlit (8501) listens on all interfaces of the container's private
# network, where only Coolify's proxy reaches it: do not publish the port on the VPS.
# The API and n8n are started again 30 seconds after a crash. If Streamlit stops, the container stops and Docker restarts it.
set -eu

for v in SUPABASE_DB_READONLY_URL SUPABASE_DB_AGENT_URL GOV_API_KEY GOV_REVIEWER_KEY GOV_WEBHOOK_KEY \
         GEMINI_API_KEY LLM_AGENT_KEY LLM_AGENT_MODEL; do
  eval "val=\${$v:-}"
  if [ -n "$val" ]; then echo "start: $v is set"; else echo "start: $v is NOT set" >&2; fi
done
unset val

export API_HOST=127.0.0.1 API_PORT=8800 GOV_API_URL=http://127.0.0.1:8800

if [ -n "${GOV_API_KEY:-}" ] && [ -n "${GOV_REVIEWER_KEY:-}" ] && [ -n "${SUPABASE_DB_AGENT_URL:-}" ]; then
  (until python -W ignore -m src.api; do echo "Governance API stopped; starting it again." >&2; sleep 30; done) &
else
  echo "Governance API not started: GOV_API_KEY, GOV_REVIEWER_KEY or SUPABASE_DB_AGENT_URL is not set." >&2
fi

# n8n (Ask the agents): imports its credentials and the workflow, then starts on port 5678.
# It receives only the variables it needs (deploy/n8n_bootstrap.py). Missing secrets leave it off; the dashboard
# still runs and Ask the agents says the agents are unavailable.
(until python -W ignore deploy/n8n_bootstrap.py; do echo "n8n stopped; starting it again." >&2; sleep 30; done) &

# Ask the agents spends the owner's model quota: limit questions per visitor and per day (dashboard/queries/ask_limits.py).
export ASK_RATE_LIMIT=1

# TLS ends at Cloudflare, so Streamlit sees plain HTTP. Name the public origin instead of turning CORS protection off.
exec python -m streamlit run dashboard/app.py \
  --server.address=0.0.0.0 --server.port=8501 --server.headless=true \
  --browser.gatherUsageStats=false \
  --server.corsAllowedOrigins="${PUBLIC_ORIGIN:-https://tiktok-operation.farisradifana.my.id}"
