# AI Governance & Operational Risk Intelligence Platform (marketplace simulation)

> **Fictional simulation.** All data is synthetic and generated for this project. All policies, teams, thresholds
> and SLAs are fictional. This project does not represent TikTok's internal architecture, policies, data or
> operational systems, and uses no confidential or real platform data.

A portfolio project that shows how a social-commerce marketplace could find risky sellers, investigate them with AI
agents, and keep every enforcement decision under human control, from raw files to an operations dashboard.

![Executive overview](portfolio/01_executive_overview.png)

## Business problem

Marketplace trust-and-safety teams face growing violation volume (counterfeits, misleading descriptions, fraud),
data spread across many systems and file formats, slow investigations and inconsistent enforcement. In the
simulation, violations grew 37.7% in 90 days while investigation SLA fell to 74.4% and 23.5% of appealed actions
were overturned.

## Objectives

1. Consolidate 13 source file formats into one validated, deduplicated data model.
2. Score every seller with transparent rules plus machine learning, and rank them into review priorities P1-P4.
3. Let AI agents answer risk, policy, investigation, root-cause and reporting questions, grounded in the data.
4. Require a human decision for every enforcement recommendation, and audit all of it.
5. Give operations leads one dashboard for health, risk, compliance, investigations, efficiency and automation.

## Architecture

```
raw files (13 formats) -> ETL (validate, dedupe, reconcile) -> Supabase Postgres (governance schema, RLS)
                                                                   |            |
                                          risk scoring + ML  <-----+            +----> Streamlit dashboard (read-only)
                                                                   |                       | reviewer decisions
                         n8n agents -> Governance API (FastAPI, fixed SQL, gov_agent) <----+
                                         -> audit log + human review queue
```

Details: [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md).

## Synthetic data methodology

- 390,000 clean records: 10,000 sellers, 50,000 products, 200,000 transactions, 30,000 violations, 25,000
  investigations, 20,000 enforcement actions, 5,000 appeals, 50,000 operational events, plus policy documents,
  incident reports and e-mails.
- Sellers follow hidden archetypes (normal, risky, fraud ring, repeat offender) that drive their behaviour. The labels
  are kept apart and used only to evaluate the models.
- Real-world mess is injected on purpose and counted: about 1% duplicates, cross-source overlaps, seven date formats,
  invalid dates, naming and ID variants, currency formats, orphan keys, conflicting records and truncated lines.

Details: [docs/DATA_GENERATION.md](docs/DATA_GENERATION.md).

## Multi-format ETL

100 files in CSV, XLSX, XLS, JSON, JSONL, XML, HTML, SQL dump, PDF (text and table), DOCX, TXT and EML, plus an
unsupported binary DAT file that must be quarantined. The pipeline detects the real format from content, extracts each source, standardises IDs,
dates, currencies and categories, removes duplicates, validates with pandera, reconciles foreign keys in dependency
order, and extracts document text. Rejected rows and removed duplicates are kept with the reason, and each run writes
a data-quality report. Details: [docs/ETL.md](docs/ETL.md).

## Good-data structure

`data\good-data\<entity>.parquet` has canonical columns, a `dq_flags` column, and the source file and row for
lineage. `rejected\` and `duplicates\` hold what was dropped, with the reason. Documents are split into chunks for
policy search.

## Supabase integration

- Schema `governance` (18 project tables, views for the dashboard and agents); schema `governance_ml` for hold-out
  labels. The `public` schema and unrelated tables are not touched.
- RLS on every table. Roles: `gov_reader` (read-only, dashboard), `gov_agent` (Governance API), admin only for
  migrations and loads.
- Numbered migrations, a one-transaction full-batch load with a batch ID, and `db.cmd verify` (26 checks).

Details: [docs/DATABASE.md](docs/DATABASE.md).

## Machine learning methodology

| Method | Precision | Recall | ROC-AUC |
|---|---:|---:|---:|
| Rule score >= high (baseline) | 0.990 | 0.538 | 0.935 |
| Isolation Forest (top 5%) | 0.973 | 0.304 | 0.920 |
| Random Forest | 0.960 | 0.868 | 0.988 |

Test split of 2,000 sellers that no model or threshold saw. Features exclude fields derived from the hidden label
(leakage controls), SQL features are tested equal to the Python features, and every model version is registered.
Details: [docs/RISK_ML.md](docs/RISK_ML.md), [docs/MODEL_CARD.md](docs/MODEL_CARD.md).

## AI agent architecture and n8n integration

- An n8n workflow (a duplicate of an existing assistant workflow; the original is never edited) routes each message to
  one of five agents: risk detection, policy analysis, investigation, root-cause analysis and reporting.
- Agents use HTTP tools on the Governance API only: seller risk and profile, risk queue, policy full-text search,
  operations metrics and reports. They cannot run their own SQL.
- Each run is logged with tools used, evidence, confidence and recommendation. Any enforcement recommendation opens a
  human review; the API, not the model, decides that.
- Ask the agents from the dashboard's **Ask the agents** page (or the n8n chat, webhook or Telegram). The page posts
  the question to the workflow's webhook with a key kept on the server, then shows the answer, the agent, the tools and
  evidence it used, and a link to the pending review when it recommends enforcement.
- Reviewers decide on the dashboard's **Human review** page: approve, reject or modify. Each decision is recorded
  once, with the reviewer and whether it overrode the AI. Nothing is executed automatically.

Details: [docs/AGENTS.md](docs/AGENTS.md), [docs/INTEGRATION.md](docs/INTEGRATION.md).

## Dashboard

Nine pages: Executive overview, Seller risk, Product compliance, Investigations, Operational efficiency, AI
automation, Ask the agents, Human review and Data architecture (ontology, taxonomy, knowledge graph, semantic model, semantic
layer, metadata). Shared filters for period, seller, category, violation type, risk, status and team.

| | |
|---|---|
| ![Seller risk](portfolio/02_seller_risk.png) | ![Investigations](portfolio/04_investigations.png) |
| ![AI automation](portfolio/06_ai_automation.png) | ![Knowledge graph](portfolio/10_data_architecture_knowledge_graph.png) |

Live: https://tiktok-operation.farisradifana.my.id (hosting in [docs/DEPLOY.md](docs/DEPLOY.md)).

All screenshots: [portfolio/](portfolio/). Details: [docs/DASHBOARD.md](docs/DASHBOARD.md).

## Installation

Windows 11, Python 3.12, [uv](https://docs.astral.sh/uv/), a Supabase project, and n8n for the agents.

```powershell
uv venv .venv --python 3.12
```

```powershell
uv pip install --python .venv -r requirements.lock
```

```powershell
Copy-Item .env.example .env
```

Fill in `.env` (database URLs, API keys). Never commit it.

## Demo

```powershell
.\scripts\generate_data.cmd --force
```

```powershell
.\scripts\run_etl.cmd --as-of 2026-12-12
```

```powershell
.\scripts\db.cmd migrate --apply
```

```powershell
.\scripts\db.cmd load
```

```powershell
.\scripts\risk.cmd train
```

```powershell
.\scripts\risk.cmd publish
```

```powershell
.\scripts\api.cmd
```

```powershell
.\scripts\dashboard.cmd
```

Open http://127.0.0.1:8501. For the plain HTML version of the same dashboard (no Streamlit), run `.\scripts\web.cmd`
and open http://127.0.0.1:8502 (see [docs/DASHBOARD.md](docs/DASHBOARD.md#html-version-no-streamlit-2026-12-16)). For the agents, import the duplicate workflow into n8n (steps in
[docs/AGENTS.md](docs/AGENTS.md)), ask a question on the Ask the agents page or in the n8n chat, and decide the resulting review on the Human review page.

## Testing methodology

- pytest suite (`.\scripts\test.cmd`): generator, ETL (raw files unchanged, rejects and duplicates accounted for),
  database checks, risk features (SQL equals Python), API auth and validation, workflow build, dashboard pages and
  number rules, integration rules.
- Live tests (`$env:GOV_LIVE_TESTS = "1"`): API endpoints as `gov_agent` inside a rolled-back transaction; dashboard
  totals compared with independent SQL.
- `.\scripts\integration.cmd`: end-to-end consistency of agent runs, reviews and evidence.
- Lint: ruff.

Latest results are in [docs/STATUS.md](docs/STATUS.md).

## Limitations

- Synthetic data: patterns were designed into the generator, so model scores overstate what real data would give.
- Runs on one machine; no hosted deployment, per-user login or load testing.
- No live agent traffic has been logged yet, so automation-effectiveness metrics are defined but not measured.
- The committed n8n workflow is an export of the live n8n workflow, which is the source of truth; the tests check its invariants, not equality with a fresh build.
- OCR is not installed: one scanned PDF stays quarantined. No type checker configured.

## Future improvements

- Hosted deployment with single sign-on and per-reviewer identity.
- pgvector retrieval next to full-text search for policy questions.
- Scheduled retraining with drift monitoring, and calibrated probabilities.
- Feedback loop: reviewer overrides as training signal for the agents and the model.
- Containerised setup and CI running the test suite on every change.

## Reports

- Business impact: [docs/BUSINESS_IMPACT.md](docs/BUSINESS_IMPACT.md)
- Project status and decisions: [docs/STATUS.md](docs/STATUS.md)
