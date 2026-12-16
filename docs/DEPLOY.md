# Hosted dashboard (Cloudflare Containers)

The dashboard runs online at https://tiktok-operation.farisradifana.my.id (also on the Worker's workers.dev address).

## How it runs

- `cloudflare/` holds a Cloudflare Worker (`src/index.ts`) and a Durable Object, `DashboardDO`, that owns one
  Cloudflare Container (scheduling policy `durable_object`, instance type `standard-1`: 4 GiB). The Worker sends every
  request to that object, which starts the container if needed, waits for Streamlit's health check and proxies the
  request, including Streamlit's WebSocket (bridged inside the object so an open session keeps the container awake).
- The image is built from the root `Dockerfile`. It holds the dashboard, `src/db`, `src/api`, n8n 2.35.7 (installed
  with Node 22 in a separate build stage) and the workflow `n8n/tiktok-governance-intelligence.workflow.json`. No data
  files, models, tests or secrets go into it (`.dockerignore`).
- `deploy/start.sh` starts three processes:
  - the Governance API on 127.0.0.1:8800 (never exposed);
  - n8n through `deploy/n8n_bootstrap.py`: it imports the workflow's 9 credentials from Worker secrets (through a
    private temporary file that is deleted at once), imports and publishes the workflow, then runs `n8n start` on port
    5678 with only the variables n8n needs (no database URL, no reviewer key; Code nodes cannot read the environment);
  - Streamlit on port 8501.
- The Worker forwards nothing to n8n except `POST /webhook/62b953ec-e867-436b-a010-ea0a0aa40127/...`, the Telegram
  Trigger's webhook, which n8n checks with Telegram's secret-token header. The n8n editor, its REST API and the
  `governance-chat` webhook are not reachable from the Internet.
- Streamlit receives `Host: container` from the container runtime, so `start.sh` allows the public origin with
  `--server.corsAllowedOrigins`. CORS protection stays on: a WebSocket from any other origin gets 403.
- The container sleeps after 15 minutes without traffic. The first visit after that waits while it starts; n8n needs
  about a minute longer than the dashboard. A Telegram message that arrives during a cold start gets 503 and Telegram
  delivers it again.
- The workflow `.github/workflows/deploy.yml` builds the image and runs `wrangler deploy` on every push to `main`
  (and on manual dispatch). It needs the Workers Paid plan, which Cloudflare Containers require.

### Scheduling policy migration (2026-12-14)

The first application used the deprecated `default` scheduling policy, which cannot be changed in place. The live
application is a second Container application, `tiktok-operation-dashboard-do`, with the `DashboardDO` class
(migration tag `v2`). With the owner's approval, the old Container application was deleted on 2026-12-14
(`npx wrangler containers delete`) and the legacy `Dashboard` class was removed with a `deleted_classes` migration
(tag `v3`).

## What works online

| Page | Online |
|---|---|
| Monitor, Operate and Govern pages (read) | Yes, through `gov_reader` (`SUPABASE_DB_READONLY_URL`), read-only session |
| Human review | Yes, through the in-container Governance API (`gov_agent`, `SUPABASE_DB_AGENT_URL`) |
| Ask the agents | Yes, through the in-container n8n, with question limits (below) |
| Telegram bot | Yes, the hosted n8n runs the workflow's Telegram Trigger (owner decision, 2026-12-14) |

Human review is open to every visitor of the public site: anyone can approve, reject or modify a pending review.
Decisions are recorded once per review and never execute enforcement (fictional simulation). The API has no rate
limit. Reset reviews from the local setup if a visitor changes them.

### Ask the agents limits

Each answer spends the owner's Gemini quota, so the hosted dashboard limits questions
(`dashboard/queries/ask_limits.py`, enabled by `ASK_RATE_LIMIT=1` in `start.sh`):

- 5 questions per visitor in any rolling hour (`ASK_LIMIT_PER_VISITOR_HOUR`), keyed by a hash of Cloudflare's
  `CF-Connecting-IP`. Kept in memory, so it resets when the container restarts.
- 100 dashboard questions for the whole site in any rolling 24 hours (`ASK_LIMIT_PER_DAY`), counted from
  `governance.ai_agent_executions` (sessions that start with `dash-`), so a restart does not reset it. If that count
  fails, the question is refused.

Telegram questions are not limited by the dashboard. The Telegram Trigger accepts only the chat IDs set in the
workflow.

### One Telegram webhook

Telegram delivers a bot's messages to one webhook only. Each time the hosted n8n starts it registers
`https://tiktok-operation.farisradifana.my.id/webhook/...` for the bot. The local n8n workflow must stay unpublished
(the owner unpublished it on 2026-12-14); publishing it again moves the bot back to the local n8n until the container
next starts.

Telegram resends an update when the webhook does not answer in time, which happens when a message wakes the
sleeping container (startup takes about 90 s). The Worker forwards each `update_id` to n8n at most once: a resend
that arrives while the first copy is still in flight waits for it, and one that arrives after a successful forward is
acknowledged without reaching n8n.

Only one bot may point its webhook at this URL. On 2026-12-16 every group message got two answers because a second
bot (the one used before the token change of 2026-12-14) was still in the group with its webhook set here: Telegram
sent the same message as two updates, one per bot, and n8n answered both through the current bot. The owner revoked
the old bot's token and the group then got one answer. If it happens again, remove the old bot from the group or call
`deleteWebhook` with its token.

## Secrets

GitHub repository secrets (Settings > Secrets and variables > Actions):

| Secret | Value |
|---|---|
| `CLOUDFLARE_API_TOKEN` | API token with Account: Workers Scripts Edit, Account: Containers Edit, Zone (farisradifana.my.id): Workers Routes Edit, DNS Edit |
| `CLOUDFLARE_ACCOUNT_ID` | The Cloudflare account ID |

Worker secrets, set once from `cloudflare/` with `npx wrangler secret put <NAME>` (paste the value when asked):

| Secret | Value |
|---|---|
| `SUPABASE_DB_READONLY_URL` | `gov_reader` pooler URL (same as in `.env`) |
| `SUPABASE_DB_AGENT_URL` | `gov_agent` pooler URL (same as in `.env`) |
| `GOV_API_KEY` | API key, at least 32 characters (same as in `.env`) |
| `GOV_REVIEWER_KEY` | Reviewer key, at least 32 characters, different from `GOV_API_KEY` (same as in `.env`) |
| `GOV_WEBHOOK_KEY` | Random key for the in-container `governance-chat` webhook. It never leaves the container, so it need not match `.env` |
| `N8N_ENCRYPTION_KEY` | Random key n8n uses to encrypt the imported credentials. Never reuse the local n8n key |
| `GEMINI_API_KEY` | Google Gemini API key for the six Gemini credentials |
| `GEMINI_API_KEY_1` to `GEMINI_API_KEY_5`, `GEMINI_API_KEY_TELEGRAM` | Optional: a separate key for `Gemini 1` to `Gemini 5` or `Gemini Telegram` |
| `TELEGRAM_BOT_TOKEN` | Token of the bot the workflow's Telegram nodes use |

Never set `SUPABASE_DB_URL` (owner role) on the Worker. `GOV_WEBHOOK_KEY` was kept off the Worker until n8n moved into
the container (2026-12-14); it now authenticates only the loopback call from Streamlit to n8n. A new secret value
reaches the container the next time it starts: run the deploy workflow again (Actions > Deploy dashboard > Run
workflow) to restart it at once. A `durable_object` container otherwise keeps running across deploys, so the Durable
Object records the Worker version (`CF_VERSION_METADATA`) that started it and restarts it on the first request after
each deploy. `start.sh` logs which secrets are set, never their values. About 90 s after n8n starts, the container log
shows one `n8n-bootstrap: telegram bot ...` line: whether Telegram's webhook points at this site, the pending update
count and Telegram's last delivery error.
