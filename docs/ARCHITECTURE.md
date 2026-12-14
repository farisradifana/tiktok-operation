# Technical Architecture

Fictional simulation: synthetic data and fictional policies. This is not TikTok's architecture.

## Components

| Layer | Technology | Code | Doc |
|---|---|---|---|
| Synthetic data | Python, Faker, openpyxl, reportlab, python-docx | `src/data_generator` | `DATA_GENERATION.md` |
| ETL | pandas, pandera, pdfplumber/PyMuPDF, BeautifulSoup, defusedxml | `src/etl` | `ETL.md` |
| Database | Supabase Postgres, schemas `governance` and `governance_ml`, RLS on | `src/db`, `db/migrations` | `DATABASE.md` |
| Risk scoring and ML | rule score (YAML weights), Isolation Forest, Random Forest (scikit-learn) | `src/risk` | `RISK_ML.md`, `MODEL_CARD.md` |
| Governance API | FastAPI + uvicorn, role `gov_agent`, fixed SQL | `src/api` | `AGENTS.md` |
| AI agents | n8n duplicate workflow: router + 5 agents, tool calls to the API | `n8n/`, `src/n8n_build` | `AGENTS.md`, `N8N_ADDED_NODES.md` |
| Dashboard | Streamlit + Plotly, role `gov_reader` | `dashboard/` | `DASHBOARD.md` |
| Integration checks | Python, read-only | `src/integration` | `INTEGRATION.md` |

## Data flow

```
raw-data\ (100 files, 13 formats, injected DQ issues; never modified)
  -> classify (real format from content) -> route -> extract -> standardise -> dedup -> validate (pandera)
  -> reconcile foreign keys -> data\good-data\*.parquet  + rejected\ + duplicates\ + DQ report
  -> db load (one transaction, batch id)  -> governance.* (18 tables)
  -> risk: features (SQL = Python, tested) -> rule score + anomaly + RF probability -> risk_scores, ml_predictions,
     model_registry
  -> read paths: dashboard (gov_reader), Governance API (gov_agent) -> n8n agents
  -> write paths: API only: ai_agent_executions, investigation_findings, human_review_decisions
```

## Security model

| Concern | Control |
|---|---|
| Credentials | `.env` only (git-ignored), `.env.example` has placeholders; nothing printed or logged |
| Least privilege | `gov_reader` read-only for analytics; `gov_agent` reads, inserts audit and review rows, and records review decisions; admin URL only for migrations and loads |
| SQL injection / AI-written SQL | fixed parameterized queries; the semantic layer builds SQL from allow-listed fragments; no free SQL from users or models |
| Model labels | hold-out labels in `governance_ml`, unreadable by `gov_reader` and `gov_agent` |
| AI actions | agents recommend only; the server decides when a human review is required; decisions recorded once (409 on repeats) |
| API keys | separate agent and reviewer keys (different, minimum length); agent key gets 403 on review endpoints |
| Network | API, dashboard and n8n bind to 127.0.0.1; the review client accepts only a local API address |
| Original n8n workflow | never edited; the duplicate is a separate workflow with its own triggers |

## Quality gates

| Gate | Command |
|---|---|
| Lint | `uvx ruff check src tests dashboard --select E,F,W,B,I --ignore E501` |
| Tests | `.\scripts\test.cmd` (set `$env:GOV_LIVE_TESTS = "1"` for live database tests) |
| Database | `.\scripts\db.cmd verify` |
| Integration | `.\scripts\integration.cmd` |
| Type checker | not configured |

## Repository layout

```
config/          risk weights and thresholds (fictional)
dashboard/       Streamlit app: app.py, app_pages/, components/, metrics/, queries/
data/            ETL output (rebuilt each run)
db/migrations/   numbered SQL migrations
docs/            this documentation
models/          trained model artefacts
n8n/             duplicate workflow export
portfolio/       dashboard screenshots
raw-data/        generated source files
scripts/         .cmd wrappers (PowerShell and cmd)
src/             data_generator, etl, db, risk, api, n8n_build, integration
tests/           pytest suite
```
