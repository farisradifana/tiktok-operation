# Hosted dashboard (Cloudflare Containers)

The dashboard runs online at https://tiktok-operation.farisradifana.my.id. The Worker's workers.dev address is off.

## How it runs

- `cloudflare/` holds a Cloudflare Worker (`src/index.ts`) and a Durable Object, `DashboardDO`, that owns one
  Cloudflare Container (scheduling policy `durable_object`, 1/2 vCPU, 2 GiB, 4 GB disk). The Worker sends every
  request to that object, which starts the container if needed, waits for Streamlit's health check and proxies the
  request, including Streamlit's WebSocket (bridged inside the object, which sees when a session is in use).
- The image is built from the root `Dockerfile`. It holds the dashboard, `src/db`, `src/api`, n8n 2.35.7 (installed
  with Node 22 in a separate build stage) and the workflow `n8n/tiktok-governance-intelligence.workflow.json`. No data
  files, models, tests or secrets go into it (`.dockerignore`).
- `deploy/start.sh` starts three processes:
  - the Governance API on 127.0.0.1:8800 (never exposed);
  - n8n through `deploy/n8n_bootstrap.py`: it imports the workflow's 7 credentials from Worker secrets (through a
    private temporary file that is deleted at once), imports and publishes the workflow, then runs `n8n start` on port
    5678 with only the variables n8n needs (no database URL, no reviewer key; Code nodes cannot read the environment);
  - Streamlit on port 8501.
- The Worker forwards nothing to n8n, which listens on loopback only. The n8n editor, its REST API and the
  `governance-chat` webhook are not reachable from the Internet.
- Streamlit receives `Host: container` from the container runtime, so `start.sh` allows the public origin with
  `--server.corsAllowedOrigins`. CORS protection stays on: a WebSocket from any other origin gets 403.
- The container sleeps after 5 minutes without use, and the first visit after that waits while it starts; n8n needs
  about a minute longer than the dashboard. See "What keeps it running".
- The workflow `.github/workflows/deploy.yml` builds the image and runs `wrangler deploy` on every push to `main`
  (and on manual dispatch). It needs the Workers Paid plan, which Cloudflare Containers require.

### What keeps it running

The container is billed while it runs, so only a person using the dashboard should keep it running (2026-12-30):

- **Use** is opening a page or a session message (a click, a filter, a question and its answer). An open tab that nobody
  touches does not count, and a session older than 30 minutes stops counting until the page is reloaded.
- After 5 minutes without use the container stops. The open page then shows Streamlit's connection error. Reload it
  to continue; unsaved filters and the chat on the page are gone. 5 minutes is also the longest wait for an answer in Ask the
  agents (`TIMEOUT_S`), so do not set it lower.
- Only opening a page starts it (`Sec-Fetch-Mode: navigate`). A forgotten tab that reconnects by itself, a prefetch
  and a POST such as Telegram's get a 503. Browsers older than about March 2023 do not send that header and cannot
  wake it.
- The Worker answers `/robots.txt` (nothing may be crawled) and refuses clients that name themselves as bots, link
  previews, monitors or scripts with a 403 (`cloudflare/src/visitors.ts`). Shared links therefore show no preview,
  and a check with `curl` needs a browser's `User-Agent` and `Sec-Fetch-Mode` headers.
- Cloudflare's metrics for December 2026 show about 0.9 GiB of memory in use and peaks near 1.5 GiB, so the `basic`
  type (1 GiB) is too small while n8n runs in the same container.
- Disk is billed at its full size, not by use: deleting files inside the container saves nothing.

### Cost limit: the container stops at $2

Cloudflare has no hard spending limit for Containers (its budget alerts only send email), so the Durable Object
enforces one (`cloudflare/src/meter.ts`):

- While the container runs, an alarm meters its running time every minute. At an estimated **$2 in any 31 days** it
  destroys the container. Visitors then get a "paused" page (503) with the date it can start again, and no request
  starts the container before that date.
- The window rolls instead of following the billing month. No billing period is longer than 31 days, so none can pass
  the limit whatever day it starts on. After a stop, the site comes back as the old days leave the window.
- The estimate is the published price with the CPU counted as always busy, and it ignores the free
  allowance of the plan: about $0.055 per running hour, so about 36 hours in 31 days. The real charge is lower.
- Not counted: network egress, the Workers Paid plan fee, Worker and Durable Object requests, other containers on the
  account, and container time before the limit was first deployed.
- Usage is kept in the Durable Object's storage, so deploys and restarts do not reset it. After a change of size, the
  hours already used are priced at the new size.
- Each stop is logged with its reason and the estimated cost (Workers > tiktok-operation > Logs).
- To change the limit, edit `COST_LIMIT_USD` in `cloudflare/src/meter.ts` and deploy. The size of the
  container, `INSTANCE` in the same file, sets both what is started and its price.
- Tests: `npm test` in `cloudflare/` (also run by the deploy workflow before each deploy).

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

### Telegram bot

The Telegram bot is no longer part of this project: its workflow moved to another one on 2026-12-29. Telegram keeps
sending the bot's messages to this site until another n8n registers its own webhook for the bot (which happens when
the bot's workflow is published there) or `deleteWebhook` is called with the bot's token. Nothing here answers them.

The Worker secrets `TELEGRAM_BOT_TOKEN` and `GEMINI_API_KEY_TELEGRAM` are no longer used. Delete them once the bot runs
in its new project.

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
| `GEMINI_API_KEY` | Google Gemini API key for the five Gemini credentials |
| `GEMINI_API_KEY_1` to `GEMINI_API_KEY_5` | Optional: a separate key for `Gemini 1` to `Gemini 5` |

Never set `SUPABASE_DB_URL` (owner role) on the Worker. `GOV_WEBHOOK_KEY` was kept off the Worker until n8n moved into
the container (2026-12-14); it now authenticates only the loopback call from Streamlit to n8n. A new secret value
reaches the container the next time it starts: run the deploy workflow again (Actions > Deploy dashboard > Run
workflow) to restart it at once. A `durable_object` container otherwise keeps running across deploys, so the Durable
Object records the Worker version (`CF_VERSION_METADATA`) that started it and restarts it on the first request after
each deploy. `start.sh` logs which secrets are set, never their values.
