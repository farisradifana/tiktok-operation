# Hosted dashboard (Cloudflare Containers)

The dashboard runs online at https://tiktok-operation.farisradifana.my.id (also on the Worker's workers.dev address).

## How it runs

- `cloudflare/` holds a Cloudflare Worker (`src/index.ts`) that forwards every request, including Streamlit's
  WebSocket, to one Cloudflare Container instance (`max_instances: 1`, instance type `basic`).
- The image is built from the root `Dockerfile`. It holds the dashboard, `src/db` and `src/api`, with the packages in
  `requirements-deploy.txt` (pinned to `requirements.lock`). No data files, models, tests or secrets go into it
  (`.dockerignore`).
- `deploy/start.sh` starts the Governance API on 127.0.0.1:8800 inside the container, then Streamlit on port 8501.
  Only Streamlit is reachable through the Worker. The API is never exposed.
- The container sleeps after 15 minutes without traffic. The first visit after that waits a few seconds while it starts.
- The workflow `.github/workflows/deploy.yml` builds the image and runs `wrangler deploy` on every push to `main`
  (and on manual dispatch). It needs the Workers Paid plan, which Cloudflare Containers require.

## What works online

| Page | Online |
|---|---|
| Monitor, Operate and Govern pages (read) | Yes, through `gov_reader` (`SUPABASE_DB_READONLY_URL`), read-only session |
| Human review | Yes, through the in-container Governance API (`gov_agent`, `SUPABASE_DB_AGENT_URL`) |
| Ask the agents | Shows "unavailable": n8n is not hosted. It runs only in the local setup |

Human review is open to every visitor of the public site: anyone can approve, reject or modify a pending review.
Decisions are recorded once per review and never execute enforcement (fictional simulation). The API has no rate
limit. Reset reviews from the local setup if a visitor changes them.

## Secrets

GitHub repository secrets (Settings > Secrets and variables > Actions):

| Secret | Value |
|---|---|
| `CLOUDFLARE_API_TOKEN` | API token with Account: Workers Scripts Edit, Account: Containers Edit, Zone (farisradifana.my.id): Workers Routes Edit, DNS Edit |
| `CLOUDFLARE_ACCOUNT_ID` | The Cloudflare account ID |

Worker secrets, set once from `cloudflare/` with `npx wrangler secret put <NAME>` (paste the value when asked):

| Secret | Same value as in `.env` |
|---|---|
| `SUPABASE_DB_READONLY_URL` | `gov_reader` pooler URL |
| `SUPABASE_DB_AGENT_URL` | `gov_agent` pooler URL |
| `GOV_API_KEY` | API key (at least 32 characters) |
| `GOV_REVIEWER_KEY` | Reviewer key (at least 32 characters, different from `GOV_API_KEY`) |

Never set `SUPABASE_DB_URL` (owner role) or `GOV_WEBHOOK_KEY` on the Worker. A new secret value reaches the container
the next time it starts.
