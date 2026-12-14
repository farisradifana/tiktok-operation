# Phase 1 — Infrastructure Audit & Architecture Proposal

Project: TikTok Shop AI Governance & Operational Risk Intelligence Platform (independent portfolio simulation).
All data is synthetic. All policies are fictional. Nothing here represents TikTok's internal systems.

Audit date: 2026-12-13. Nothing was modified outside `F:\tiktok-operation\docs\` during this phase.

---

## 1. Infrastructure audit

| Area | Finding | Status |
|---|---|---|
| Project dir `F:\tiktok-operation` | Contains only an empty `raw-data\`. Not a git repository. | Greenfield |
| Python | 3.12.1 (system) and uv 0.13.14 (also has CPython 3.11). | OK |
| Node | v24.18.0 | OK |
| Docker | Not installed. | Missing |
| n8n | 2.35.7 installed globally (npm), running, listening on `127.0.0.1:5678` only. | OK |
| Supabase `<project_ref>` | The Supabase connector in this session sees only project `Kata10` (`<other_project_ref>`). Calls against `<project_ref>` return "permission denied". The `plugin:supabase` connector needs a new sign-in. No local `.env` or env var references this project. | **BLOCKED** |

### Installed Python packages relevant to the project
Present: pandas 2.2.3, numpy 2.2.0, openpyxl 3.1.5, pymupdf, python-docx 1.2.0, beautifulsoup4, lxml, reportlab, scikit-learn 1.6.1, SQLAlchemy 2.0.46, psycopg2-binary 2.9.11, fastapi, uvicorn, httpx, pydantic 2, python-dotenv, filetype.

Missing (needed): pandera, pdfplumber, xlwt + xlrd (real legacy `.xls` write/read), sqlparse, streamlit, plotly, pytest, faker.
Optional: sentence-transformers (local embeddings) — only if Gemini embeddings are not used.

Recommendation: a project-local `uv` virtual env (`.venv`) with a pinned `requirements.txt`, so the system Python is not changed.

### Installed skills (located and checked)
| Requested skill | Found | Path / plugin |
|---|---|---|
| Dashboard Design | Yes (v2.3.1) | `~/.claude/plugins/cache/dashboard-design-skill/dashboard-design/2.3.1/skills/dashboard-design/SKILL.md` |
| Data Analytics | Yes | plugin `data-analytics-skills` (analytics-engineer, business-intelligence, data-analyst, data-scientist, ml-ops-engineer, statistical-analyst) |
| Data Visualization | Yes | skill `dataviz`; also `data:data-visualization` |
| "Agentic" skills | Yes — 5 bundles enabled from marketplace `agentic-awesome-skills` | `agentic-bundle-essentials` (concise-planning, lint-and-validate, systematic-debugging, test-driven-development), `agentic-bundle-aas-data-analytics` (data-quality-frameworks, kpi-dashboard-design, postgres-best-practices, sql-optimization-patterns, data-storytelling, database-architect), `agentic-bundle-design-studio`, `agentic-bundle-aas-documents-presentations`, `agentic-bundle-aas-marketing-seo-growth` |

Available in the marketplace but **not enabled** (would be useful for Phase 6): `agentic-bundle-aas-automation-builder` (n8n-workflow-patterns, workflow-automation) and `agentic-bundle-aas-agent-mcp-builder` (ai-agents-architect, rag-engineer, rag-implementation, llm-evaluation). Enabling them is the user's choice.

Planned skill use per phase:
- Planning / every phase: `agentic-bundle-essentials:concise-planning`, `lint-and-validate`, `test-driven-development`, `systematic-debugging`.
- Phase 3 ETL: `agentic-bundle-aas-data-analytics:data-quality-frameworks`.
- Phase 4 DB: `agentic-bundle-aas-data-analytics:postgres-best-practices`, `database-architect`, `sql-optimization-patterns`, plus `supabase:supabase-postgres-best-practices`.
- Phase 7 dashboard: `dashboard-design`, `dataviz`, `agentic-bundle-aas-data-analytics:kpi-dashboard-design`, `data-storytelling`, `developing-with-streamlit`.

---

## 2. Existing n8n workflow analysis

File: `F:\Orca\Content Planner\infra\n8n\assistant-chat.workflow.json` (55,926 bytes). The path in the brief (`assistant-chat.workflow\.json`) is this file. Workflow name: "Content Planner assistant chat", `active: false` in the file, 31 nodes.

It lives inside the `Content Planner` git repo, with its own tests (`assistant-chat.test.mjs`, `check-node-params.mjs`, `import-check.mjs`, `hosts-sync.test.mjs`). **It will not be edited.** The duplicate goes to `F:\tiktok-operation\n8n\`.

### Execution flow
```
Telegram Trigger (v1.5, cred "Telegram assistant bot")
  -> allowed (IF: text 1..4096 chars, private chat or @mention)
       false -> No Operation
  -> extract-refs (Code: media references, ALLOWED_HOSTS)
  -> AI Agent (v3.1, maxIterations, returnIntermediateSteps, systemMessage)
        ai_languageModel : Google Gemini Chat Model (models/gemini-3.6-flash, cred "Gemini")
        ai_memory        : Simple Memory (buffer window, per chat)
        ai_outputParser  : Structured Output Parser (kind + refs)
        ai_tool          : News Search (RSS Read Tool, fixed Google News host)
     error -> Send Error
  -> reply-check (Code: builds safe sends, strips links)   error -> Send Error
  -> by kind (Switch, 17 outputs) -> split -> Telegram Send Message | Send Rich | Send Photo/Video/Animation/Audio/Document/Sticker | Send Group 2..10
     every send error -> Send Fallback
```

### Reusable components
- **AI Agent + Gemini model + Simple Memory**: the orchestration core. Reuse with a new system prompt and new tools.
- **Credentials**: `Gemini` (Google Gemini API) is reusable. No Postgres/Supabase, OpenAI or Anthropic credential exists in the file.
- **Guard pattern** (`allowed` -> agent -> `reply-check`): the same "validate in, sanitize out" pattern fits the governance flow.
- **Error branches** (Send Error / Send Fallback): reuse.

### Critical integration risk — shared Telegram bot
A Telegram bot has exactly one webhook. If the duplicate is activated with the same `Telegram assistant bot` credential, it takes the webhook from the original, and the original stops receiving messages. This breaks the rule "the original workflow must remain fully usable".

Proposal: the duplicate keeps every original node (preserved, as required), and gets a **new entry point**: n8n's built-in **Chat Trigger** (local chat UI, no Telegram) plus a **Webhook** for the dashboard. The copied Telegram Trigger stays in the file but must be pointed at a **separate bot credential** before the duplicate is ever activated. The duplicate will not be activated without your explicit approval.

### Planned extensions (duplicate only)
- Intent router: a Code node (keyword + rule classifier) with an LLM fallback, routing to five agents.
- Five specialised agents as n8n "AI Agent Tool" sub-agents (Risk Detection, Policy Analysis, Investigation, RCA, Reporting), each sharing the Gemini credential.
- Data tools: **Postgres Tool** nodes with fixed, parameterized SQL (`$1`, `$2`) over read-only views. No free-form SQL from the model.
- Analytics tools: **HTTP Request Tool** nodes to a local FastAPI (`/risk/{seller_id}`, `/ml/anomaly`, `/rag/search`, `/reports/{type}`).
- Audit: a Postgres insert into `ai_agent_executions` on every run (success and error path).
- HITL: recommendations with action `suspend`/`ban`/`critical` are written to `human_review_decisions` as `pending`, never executed.

---

## 3. Database assessment

**Blocked.** The target project `<project_ref>` could not be inspected: the available Supabase connector belongs to an account that only sees project `Kata10`, and the `plugin:supabase` connector refused its stored sign-in.

What is needed from you (one of these):
1. Sign in the Supabase connector with the account that owns `<project_ref>` (re-authorize `plugin:supabase` via `/mcp` in a terminal `claude` session, or the connector settings in the app). Then I inspect schemas read-only.
2. Or create `F:\tiktok-operation\.env` yourself (never paste it in chat) with `SUPABASE_DB_URL=postgresql://...` (pooler URL). I then inspect with a read-only session (`SET default_transaction_read_only = on`).

Plan once access exists (no change before your approval):
- Read-only inventory: schemas, tables, row counts, extensions (`vector`), RLS state, DB size, plan limits.
- All project objects go in a **dedicated schema `governance`** (plus `governance_ref` for views), so no existing `public` table is touched.
- Size check: ~390k rows across 8 tables plus documents/embeddings ≈ 150–250 MB. The Supabase free tier caps the database at 500 MB — feasible, but the transactions table and embeddings must stay lean.
- Exposure: `governance` is not added to the PostgREST exposed schemas. RLS enabled on every table anyway (default deny). Dashboard and n8n use a dedicated **read-only role** `gov_reader` (SELECT on views only); the ETL loader uses a separate `gov_loader` role. The service-role key is not needed.

---

## 4. Recommended architecture

```
F:\tiktok-operation\raw-data\         <- flat inbox (all generated source files, mixed formats)
          |  src/file_classifier  (extension + magic bytes + content sniff)
          v
data\classified\<format>\  ->  data\extracted\{structured,unstructured}\
          |  src/etl  (transform, pandera validation, dedup, standardise, reconcile, lineage)
          v
data\good-data\<entity>\*.parquet + data_quality_reports\   (rejected\, quarantine\, etl_logs\)
          |  src/etl/load  (psycopg2, COPY, incremental by batch_id)
          v
Supabase Postgres  schema governance  (tables, views, materialized views, audit, pgvector)
     |                         |                               |
Streamlit + Plotly        FastAPI (risk, ML, RAG,          n8n duplicate workflow
6 dashboard pages         reports; read-only role)         Chat Trigger -> router -> 5 agent tools
(read-only role)                                           -> Postgres Tool (param SQL) / HTTP Tool
                                                           -> audit log + HITL queue
```

Decisions:
- **Raw location**: per your instruction, initial raw files go to `F:\tiktok-operation\raw-data\` (this replaces `data/inbox/` from the brief). Generated in one flat folder, as your dataset rule requires.
- **Storage format for good-data**: Parquet (needs `pyarrow`) plus CSV export for portability. Alternative: CSV only, if you prefer no extra dependency.
- **RAG**: Supabase pgvector if the `vector` extension is available; otherwise local ChromaDB. Embeddings: Gemini `text-embedding` via the existing Gemini key (no new provider).
- **LLM**: existing Gemini credential only. No Claude/OpenAI credential exists in the infra; adding one is your choice.
- **Docker**: not installed. Dockerfile and compose file will be written but reported as **untested** unless you install Docker Desktop.
- **No LangGraph**; n8n is the orchestrator, as the brief requires.

---

## 5. Data generation strategy

- One generator package `src/data_generator`, seed `20261213`, Faker for names, numpy for distributions.
- Entities and targets: sellers 10k, products 50k, transactions 200k, violations 30k, investigations 25k, enforcement 20k, appeals 5k, operational events 50k (= 390k).
- Latent truth: each seller gets a hidden archetype (normal ~82%, risky ~12%, fraud ring ~3%, repeat offender ~3%). Behaviour (refund rate, transaction bursts, violation rate) is drawn from the archetype. The archetype is written **only** to a separate held-out label file, so ML has an independent ground truth instead of rule-derived scores.
- Chronology enforced: registration < listing < transaction < violation < investigation start < end < enforcement < appeal.
- Injected noise (~3–5%): duplicates, missing values, mixed date formats (`2026-03-01`, `01/03/2026`, `Mar 1 2026`, epoch), currency strings (`Rp 150.000`, `$12.50`), naming variants (`Fashion`/`fashion `/`FASHION_APPAREL`), orphan IDs, false-positive detections, overturned appeals, SLA breaches.
- File spread (example): sellers split across `seller_master.xlsx` + `seller_verification.csv`; products in JSON (nested) + XLS (legacy team export); transactions in monthly CSVs + one SQL INSERT dump; violations in CSV + PDF tables; enforcement in XML; appeals as EML threads; operational events as JSON-lines + HTML report tables; policies/SOPs/RCAs/incident reports as PDF, DOCX, TXT; one scanned-image PDF (OCR-needed case), one password-protected PDF, one corrupted file, one unsupported format.
- Every fictional policy document carries the banner: "FICTIONAL POLICY — portfolio simulation, not a TikTok policy".
- Assumptions documented in `docs/DATA_GENERATION.md`.

## 6. Multi-format ETL design

- `classify`: `filetype` magic bytes + extension + content sniff (e.g. `.txt` that is actually CSV, `.xls` that is HTML). Mismatch logged.
- `extract`: one extractor per format, common output contract `(records: DataFrame | text, metadata: source_file, sha256, page/sheet/row ref)`.
- `transform`: column mapping per source -> canonical schema, type coercion, date and currency parsing.
- `validate`: pandera schemas per entity; failing rows -> `data/rejected/` with reason; suspicious files -> `quarantine/`.
- `dedup`: exact hash + key-based (same entity id) + fuzzy for seller names; duplicates kept in a log, never silently dropped.
- `reconcile`: referential integrity across entities; orphans go to rejected with reason.
- `lineage`: every good-data row keeps `source_file`, `source_ref`, `etl_batch_id`.
- `etl_execution_logs`: one row per file per run (all fields listed in the brief).
- Idempotent re-runs: file sha256 registry; an unchanged file is skipped.

## 7. Dashboard design strategy

- Streamlit multipage, Plotly, one data-access layer (`dashboard/queries/*.sql` executed through one module), metric definitions in `config/metrics.yaml` with documented SQL; each KPI is tested against a direct SQL query.
- Six pages per the brief; each page starts from its business question; KPIs limited to the listed ones.
- Design rules from the `dashboard-design` skill: first-glance question per page, quiet palette with colour only on what needs attention, goal beside the number, honest numbers (same value everywhere), empty/loading/error states, screenshot QA pass.

## 8. Security considerations

- Secrets only in `.env` (git-ignored); `.env.example` with placeholders. No keys in code, workflow JSON or docs.
- Separate DB roles: `gov_reader` (dashboard, n8n, API reads), `gov_loader` (ETL). No service-role key in the app.
- n8n tools run fixed parameterized SQL only; LLM output never becomes SQL.
- RAG content is synthetic, but retrieved text is still treated as data (prompt-injection guard in system prompts and output checks).
- HITL: no enforcement action is executed by an agent; critical recommendations go to a pending queue.
- n8n stays on `127.0.0.1`; the duplicate stays inactive until you approve, and needs its own Telegram bot if Telegram is used.
- Synthetic data only; no real PII (Faker), no TikTok data.

## 9. Implementation roadmap

| Phase | Output | Needs from you |
|---|---|---|
| 2 Synthetic data | generator + ~40–60 mixed-format files in `raw-data\` + docs | approval of strategy above |
| 3 ETL | classifier, extractors, validation, good-data, DQ reports, tests | — |
| 4 Supabase | migrations in `governance` schema, roles, RLS, views, load | **DB access + approval to create schema/roles** |
| 5 Risk + ML | rule score, Isolation Forest, Random Forest vs held-out labels, model card | — |
| 6 n8n | duplicate workflow + 5 agent tools + audit + HITL, docs | Postgres credential in n8n (you enter it); separate bot if Telegram |
| 7 Dashboard | 6 Streamlit pages + visual QA | — |
| 8 Integration | end-to-end tests, HITL test | — |
| 9 Docs | README, architecture, business impact report, screenshots | — |

## 10. Open decisions / risks

1. **Supabase access** (blocker for Phase 4 only; Phases 2–3 can start now).
2. Free-tier 500 MB limit — keep transactions narrow; embeddings ≈ a few MB.
3. Docker not installed — container files would be untested.
4. Telegram webhook clash — resolved by a separate entry point (see §2).
5. Project-local venv + new packages (pandera, pdfplumber, xlwt, xlrd, sqlparse, streamlit, plotly, pytest, faker, pyarrow).
6. Git: the folder is not a repo. Recommend `git init` with a `.gitignore` that excludes `.env`, `raw-data/`, `data/` and model files.
