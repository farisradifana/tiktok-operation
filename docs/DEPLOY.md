# Hosted dashboard (VPS, Coolify)

The dashboard runs online at https://tiktok-operation.farisradifana.my.id, on the owner's VPS, always on. Coolify
(https://coolify.farisradifana.my.id) starts and restarts it. GitHub Actions builds the image: building on the VPS filled its
memory. The site moved to the VPS on 2026-12-31 from Cloudflare Containers.

## How it runs

- `.github/workflows/image.yml` builds the root `Dockerfile` on each push to `main` that changes more than docs: the
  dashboard, `src/db`, `src/api`, n8n 2.35.7 (installed with Node 22 in a separate build stage, without the files it
  never loads) and the workflow `n8n/tiktok-governance-intelligence.workflow.json`. No data files, models, tests or
  secrets go into the image (`.dockerignore`).
- The workflow starts the new image with the VPS's limits and made-up keys (`.github/smoke-image.sh`). Only an image that
  passes goes to the public package `ghcr.io/farisradifana/tiktok-operation`, tagged with the full commit SHA and `latest`.
- Coolify deploys `deploy/coolify.Dockerfile`, which names one of those images by commit SHA. It installs and compiles
  nothing, so a deploy costs the VPS a download.
- `deploy/start.sh` starts three processes:
  - the Governance API on 127.0.0.1:8800 (never exposed);
  - n8n through `deploy/n8n_bootstrap.py`: it imports the workflow's credentials from environment variables (through a
    private temporary file that is deleted at once), imports and publishes the workflow, then runs `n8n start` on
    127.0.0.1:5678 with only the variables n8n needs (no database URL, no reviewer key; Code nodes cannot read the
    environment);
  - Streamlit on port 8501.
- The API and n8n start again 30 seconds after a crash. If Streamlit stops, Docker restarts the container.
- Visitors reach it through Cloudflare: DNS, then the VPS's Cloudflare Tunnel, then Coolify's proxy (Traefik), then port
  8501. No port of this application is published on the VPS. The n8n editor, its REST API, the `governance-chat` webhook
  and the Governance API are not reachable from the Internet.
- This n8n is separate from the other n8n on the same VPS (`radifan-agent`).
- n8n needs about a minute longer than the dashboard after a start. Until then Ask the agents says it is unavailable.

## Coolify settings

| Setting | Value |
|---|---|
| Source | Public repository `https://github.com/farisradifana/tiktok-operation`, branch `main` |
| Build pack | Dockerfile, `/deploy/coolify.Dockerfile`. Never `/Dockerfile`: that builds everything on the VPS |
| Auto-deploy | On, through the GitHub push webhook |
| Watch path | `deploy/coolify.Dockerfile`, so only a new image starts a deploy |
| Port | 8501 exposed, none published |
| Domain | `http://tiktok-operation.farisradifana.my.id` (HTTPS ends at Cloudflare) |
| Container name | Fixed, so a deploy stops the old container before it starts the new one. The VPS has too little memory for two |
| Memory limit | 1536 MB, or 2560 MB with swap, so this application cannot starve the others on the VPS |
| CPU limit | 1 of the VPS's 2 CPUs, for the same reason |
| Build arguments | Managed manually in Dockerfile, with Docker BuildKit secrets, so no variable enters the image |
| Health check | The one in `deploy/coolify.Dockerfile`; Coolify's own check stays off |

Tunnel route (Cloudflare dashboard > Networking > Tunnels > `vps-radifan` > Routes): `tiktok-operation.farisradifana.my.id` to
`http://127.0.0.1:80`.

## Deploy a change

Push it to `main`. The rest runs by itself in about 10 minutes:

1. The **Image** run on GitHub Actions builds, tests and publishes the image. A failed test stops here, and the site keeps
   its current version.
2. The run writes the new SHA into `deploy/coolify.Dockerfile` as the commit "Deploy image ...".
3. That commit's webhook makes Coolify deploy the image. The site is down for less than a minute meanwhile.
4. The run deletes every older image from the package, so only the current one is left.

Run `git pull` before the next push, because step 2 adds a commit to `main`.

The webhook (GitHub repository > Settings > Webhooks) is signed with a secret that belongs to this application only, so it
cannot touch anything else on the VPS. The watch path keeps other pushes from restarting the site.

## Roll back

No older image is kept. Revert the bad commit with `git revert` and push: this builds and deploys a new image, in about 10
minutes.

## Secrets

They live in Coolify, under the application's Environment Variables, and nowhere in this repository. To set them:

1. Run `.\scripts\vps_env.cmd`. It copies the variables below from `.env` to the clipboard and prints their names only.
2. In Coolify, open Environment Variables > Developer view, paste under Production, save, and redeploy. Then check
   that each variable is runtime-only: Coolify 4.7.13 ignored the pasted comment lines that ask for it.

| Variable | Value |
|---|---|
| `SUPABASE_DB_READONLY_URL` | `gov_reader` pooler URL |
| `SUPABASE_DB_AGENT_URL` | `gov_agent` pooler URL |
| `GOV_API_KEY`, `GOV_REVIEWER_KEY` | API key and reviewer key, at least 32 characters, different from each other |
| `LLM_AGENT_KEY`, `LLM_AGENT_MODEL` | Key and model name in 9Router. With both set, all five agents use them. After a change, press Redeploy |
| `LLM_AGENT_BASE_URL` | Optional: another OpenAI-compatible service. Default `http://9router:20128/v1`, the 9Router on this VPS, reached over Docker's private network |
| `GEMINI_API_KEY` | Google Gemini API key, used by the agents only when the two `LLM_AGENT` variables are not both set |
| `GEMINI_API_KEY_1` to `GEMINI_API_KEY_5` | Optional: a separate key for `Gemini 1` to `Gemini 5` |
| `GOV_WEBHOOK_KEY` | Random, made new by the script. It never leaves the container |

`N8N_ENCRYPTION_KEY` is not needed: `deploy/n8n_bootstrap.py` makes a new one at each start, because the n8n database
starts empty each time.

Never set `SUPABASE_DB_URL` (owner role) on the VPS. `start.sh` logs which secrets are set, never their values.

## What works online

| Page | Online |
|---|---|
| Monitor, Operate and Govern pages (read) | Yes, through `gov_reader`, read-only session |
| Human review | Yes, through the Governance API (`gov_agent`) |
| Ask the agents | Yes, through the n8n in the same container, with question limits (below) |

Human review is open to every visitor of the public site: anyone can approve, reject or modify a pending review.
Decisions are recorded once per review and never execute enforcement (fictional simulation). The API has no rate
limit. Reset reviews from the local setup if a visitor changes them.

### Ask the agents limits

Each answer spends the owner's model quota, so the hosted dashboard limits questions
(`dashboard/queries/ask_limits.py`, enabled by `ASK_RATE_LIMIT=1` in `start.sh`):

- 5 questions per visitor in any rolling hour (`ASK_LIMIT_PER_VISITOR_HOUR`), keyed by a hash of Cloudflare's
  `CF-Connecting-IP`. Kept in memory, so it resets when the container restarts or is redeployed.
- 100 dashboard questions for the whole site in any rolling 24 hours (`ASK_LIMIT_PER_DAY`), counted from
  `governance.ai_agent_executions` (sessions that start with `dash-`), so a restart does not reset it. If that count
  fails, the question is refused.
