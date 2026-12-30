# Project Status

Last update: 2026-12-14

| Phase | Status | Notes |
|---|---|---|
| 1 Audit | Done | `docs/PHASE1_AUDIT.md` |
| 2 Synthetic data | Done | 100 files in `raw-data\`, 390,000 clean records; `docs/DATA_GENERATION.md` |
| 3 ETL | Done | `docs/ETL.md`; good-data in `data\good-data\`; DQ report `data\data_quality_reports\dq_report_latest.md` |
| 4 Supabase | Done | `docs/DATABASE.md`; schemas `governance` + `governance_ml`, 440k rows loaded, RLS on, role `gov_reader` (password set by owner); `db.cmd verify` 26/26 |
| 5 Risk analytics + ML | Done | `docs/RISK_ML.md`, `docs/MODEL_CARD.md`; rule score + Isolation Forest + Random Forest; migration 0002 applied; 10,000 risk scores published, SQL features = Python features |
| 6 n8n AI agents | Done; imported and published by the owner (2026-12-13) | `docs/AGENTS.md`, `docs/N8N_ADDED_NODES.md`. Migration 0003 applied (audit + HITL tables, role `gov_agent`, FTS index). Governance API `src/api`. Duplicate workflow `n8n/tiktok-governance-intelligence.workflow.json`: 31 original nodes + 49 added; passes the original's `check-node-params` and `import-check`. Original unchanged (SHA-256 checked). |
| 7 Dashboard | Done | `docs/DASHBOARD.md`. Streamlit + Plotly, 9 pages (Ask the agents and Human review added in Phase 8) incl. Data Architecture (6 layers), read-only `gov_reader`, fixed parameterized SQL, semantic layer from allow-listed fragments. Agent-API run of every page, live known-totals tests. |
| 8 Integration | Done | `docs/INTEGRATION.md`. Ask the agents page (chat via the n8n webhook, key server-side; needs `GOV_WEBHOOK_KEY` in `.env`), Human review page (decisions via the Governance API, reviewer key server-side), `.\scripts\integration.cmd` (18 read-only checks: audit/review consistency, evidence-ID grounding, API key rules). 18/18 pass after the first live runs (2026-12-13) |
| 9 Final validation + docs | Done | `README.md`, `docs/ARCHITECTURE.md`, `docs/BUSINESS_IMPACT.md`; 14 screenshots in `portfolio\` (`scripts\capture_portfolio.py`). Full suite 230 tests: 229 pass, 1 fails by design (owner's n8n export) |
| Hosting | Set up 2026-12-14 | Dashboard + Governance API on Cloudflare Containers, deployed by GitHub Actions; `docs/DEPLOY.md`. 2026-12-14: moved to the `durable_object` scheduling policy; n8n (Ask the agents with question limits) runs in the container. 2026-12-30: the container stops at an estimated $2 in any 31 days, and after 5 minutes without use (1/2 vCPU, 2 GiB, 4 GB; only opening a page starts it) |

## Commands (PowerShell or cmd, from the project root)

- Generate data: `.\scripts\generate_data.cmd --force`
- Run ETL: `.\scripts\run_etl.cmd --as-of 2026-12-12` (add `--force` to rebuild)
- Database: `.\scripts\db.cmd inspect | migrate [--apply] | load [--replace] | verify`
- Risk and ML: `.\scripts\risk.cmd train | publish | status`
- Governance API: `.\scripts\api.cmd` (127.0.0.1:8800)
- n8n workflow: the source of truth is the live workflow in n8n; `n8n/tiktok-governance-intelligence.workflow.json` is its export. Do not run `.\scripts\build_workflow.cmd`: a fresh build would overwrite the export.
- Dashboard: `.\scripts\dashboard.cmd` (127.0.0.1:8501)
- Tests: `.\scripts\test.cmd` (230 tests; set `$env:GOV_LIVE_TESTS = "1"` to include the 2 live API and 2 live dashboard tests)
- Integration checks: `.\scripts\integration.cmd`

## Environment

- Project venv: `.venv` (Python 3.12, created with uv). Pinned versions in `requirements.lock`.
- Secrets: `.env` (git-ignored), template `.env.example`.
- Docker: not installed; container files will be untested.
- Tesseract: not installed; the scanned PDF stays quarantined (needs OCR).

## Decisions

- Raw source files live in `raw-data\` (flat), replacing `data/inbox/` from the brief.
- All database objects go in schema `governance`; `public` stays untouched.
- n8n: the original `F:\Orca\Content Planner\infra\n8n\assistant-chat.workflow.json` is never edited.
- ML ground truth comes from hidden archetypes (`ml_holdout_*` files), not from rule scores.
- Generator fix (Phase 3): epoch dates were written as `1` because of a datetime unit bug in `noise.py`; fixed, test added, raw-data regenerated.
- ETL rebuilds its own `data\` subfolders on each run; `raw-data\` is never modified.
- `none` is a real enum value (refund_status, error_type), not a null token.
- Derived summary files (anomaly report, weekly governance report) are archived, not loaded; metrics are recomputed.
- Only one extra DB role, `gov_reader` (read-only). Migrations and loads use the admin URL from `.env`; no `gov_loader` role.
- Hold-out labels live in schema `governance_ml`, which `gov_reader` cannot read.
- Loads are full-batch: `load --replace` empties and reloads the 18 project tables in one transaction.
- Rule-score weights and thresholds live in `config/risk_config.yaml` (experimental assumptions). The transaction-anomaly thresholds are set from population percentiles, not from labels.
- ML features exclude `seller_status`, the watchlist and seller notes: in the simulation they are derived from the hidden label.
- Agents reach the database only through the Governance API (fixed parameterized queries) as role `gov_agent`; n8n holds only the API key. The server, not the model, decides when a recommendation needs human review.
- Policy retrieval uses Postgres full-text search, not vectors, to avoid new infrastructure and embedding cost. pgvector stays an option.
- The Telegram bot moved to another project (owner decision, 2026-12-29). The governance workflow, the Worker and the container hold nothing for it; the workflow's only entry point is its authenticated Webhook. This replaces the older Telegram notes below.
- `risk_scores` holds the latest snapshot only. `ml_predictions` and `model_registry` keep every published model version.

- n8n duplicate (2026-12-13): the committed file is the live n8n workflow `6YbXZldk30fue6rx` (80 nodes, saved 2026-12-13 14:43 UTC), pulled from the n8n server, with the `Governance Agents` tool and without the removed `Governance Chat Trigger`. The owner decided the export is the source of truth, not a fresh build: `tests/test_workflow.py` checks its invariants on that file (original nodes, types and wiring kept, read-only GET tools, audited webhook with header auth, credentials by reference, no literal secrets) and the build-equality test was removed. Update 2026-12-29: the 32 Telegram nodes were taken out of the committed file, which now has the 48 governance nodes and a fresh `versionId`; the copy in the owner's local n8n (unpublished) still has all 80 until it is re-imported.

## Phase 7 requirements added by the owner (2026-12-13)

Dashboard gets a **Data Architecture** page that explains the six layers, each shown with this project's own (fictional) objects, not retail examples:

1. Ontology: entities (seller, product, transaction, violation, investigation, enforcement, appeal), their relationships, and logical rules (for example, a chargeback rate above the configured cap raises the transaction-anomaly component; an appeal date must follow its enforcement date).
2. Taxonomy: hierarchies such as violation type and severity, product category and policy risk category, enforcement severity, review priority P1-P4.
3. Knowledge graph: facts as triples, for example seller -> sells -> product -> flagged_by -> violation -> investigated_by -> investigation -> results_in -> enforcement -> appealed_by -> appeal.
4. Semantic model: one definition, formula and owner for each metric (refund rate, chargeback rate, confirmed violation rate, rule risk score, SLA breach rate, ML precision/recall).
5. Semantic layer: users pick metric x dimension, and the app builds parameterized SQL over approved views (no hand-written SQL).
6. Metadata: column profiles, ownership, classification, lineage (raw file -> ETL batch -> table), and data-quality checks from the ETL reports.

## Owner steps open

- Phase 4: set the `gov_reader` password and `SUPABASE_DB_READONLY_URL` (`docs/DATABASE.md`).
- Phase 6: keys, `gov_agent` password, `SUPABASE_DB_AGENT_URL` and the n8n credentials `Governance API` and
  `Governance Webhook Key` are set (owner, 2026-12-13). The owner imported and published the duplicate (2026-12-13). `GOV_WEBHOOK_KEY` added and two live questions answered from the Ask the agents page (2026-12-13). Live fixes made by the owner in n8n: webhook node on `Governance Webhook Key`, all 20 API nodes on `Governance API`, and `$(...).item` replaced by `$(...).first()` in the 5 agent memory keys and in gov-audit-payload, gov-audit-error and gov-reply (the builder `src/n8n_build/build.py` has the same fix). Still open: decide review #14 on the Human review page.
- Hosting (2026-12-14): the owner unpublished the local n8n workflow so the hosted n8n owns the Telegram webhook.
  All secrets are set. Verified live on 2026-12-14: Ask the agents answers (with audit and review queueing) and the
  Telegram bot replies. The legacy Container application and the `Dashboard` class were deleted with the owner's
  approval (migration `v3`). Each deploy or secret change now restarts the container on the next request.

## Latest checks (2026-12-13)

- `uvx ruff check src tests dashboard --select E,F,W,B,I --ignore E501`: pass
- `GOV_LIVE_TESTS=1 pytest` (full suite): 230 tests, 229 pass, 1 fail (`test_committed_file_matches_a_fresh_build`, by design)
- `.\scripts\db.cmd verify`: 26/26
- `.\scripts\integration.cmd`: 18/18 (2 live agent runs from the Ask the agents page, review #14 pending)
- Type checker: not configured
