# Database (Phase 4)

Supabase Postgres 17. Every project object is in schemas `governance` (data) and `governance_ml` (hold-out labels).
Other schemas are not touched. All data is synthetic and fictional.

## Commands (PowerShell or cmd, from the project root)

```powershell
.\scripts\db.cmd inspect
```

```powershell
.\scripts\db.cmd migrate
```

```powershell
.\scripts\db.cmd migrate --apply
```

```powershell
.\scripts\db.cmd load
```

```powershell
.\scripts\db.cmd load --replace
```

```powershell
.\scripts\db.cmd verify
```

| Command | Effect |
|---|---|
| `inspect` | Read-only inventory: schemas, tables, extensions, size, roles. Changes nothing. |
| `migrate` | Lists pending files in `db\migrations\`. `--apply` runs each one in its own transaction and records it in `governance.schema_migrations`. Refuses to run if a `governance` schema exists that these migrations did not create, or if an applied file was edited later. |
| `load` | Copies the latest ETL batch (`data\etl_registry.json`) into the tables with `COPY`, in one transaction. If the tables already hold data, it refuses unless you add `--replace`. `--replace` empties only the 18 project data tables and reloads them. Audit tables are kept. |
| `verify` | Compares row counts with the parquet files and checks RLS, `anon`/`authenticated`/`public` access, `gov_reader` privileges and the last load status. Exit code 1 if any check fails. |

Credentials: `SUPABASE_DB_URL` (admin, used only by `migrate` and `load`) comes from `.env`. Connections require TLS. Error messages never show the user or the password. A password with special characters must be percent-encoded in the URL (`@` becomes `%40`).

## Objects

| Kind | Objects |
|---|---|
| Core tables | `sellers`, `products`, `transactions`, `violations`, `investigations`, `enforcement`, `appeals`, `operational_events` |
| Side and reference tables | `investigators`, `seller_kyc_checks`, `seller_watchlist`, `seller_notes`, `ref_violation_type`, `ref_sla_target` |
| Documents (RAG source) | `documents`, `document_chunks`. Embeddings come in a later migration. `pgvector` is available but not enabled. |
| Audit | `schema_migrations`, `etl_file_log` (one row per raw file per batch), `etl_load_log` (one row per load) |
| Hold-out | `governance_ml.seller_labels`, `governance_ml.violation_labels`. Only for model evaluation. No read access for `gov_reader`. |
| Views | `v_seller_overview`, `v_violation_monthly`, `v_ops_sla_daily`. All use `security_invoker`, so the caller's rights and RLS apply. |
| Risk and ML (0002) | `analytics_settings`, `model_registry`, `risk_scores`, `ml_predictions`, materialized view `mv_seller_features`, views `v_seller_risk` and `v_risk_summary`. See `docs/RISK_ML.md`. |
| Agents and human review (0003) | `ai_agent_executions`, `investigation_findings`, `human_review_decisions`, views `v_review_queue`, `v_agent_activity`, `v_hitl_summary`, full-text index `document_chunks_fts`, role `gov_agent`. See `docs/AGENTS.md`. |

Constraints mirror the ETL validation: ID formats, allowed values, ranges, and foreign keys in dependency order. `investigations.investigator_id` has no foreign key on purpose: unknown investigator IDs are kept and flagged in `dq_flags`. Every data row carries `dq_flags`, `source_file`, `source_ref`, `etl_batch_id` and `loaded_at`.

## Access model

- RLS is on for every table in both schemas. No policies exist for `anon` or `authenticated`, so they are denied. The schemas are not exposed through the Supabase API.
- `gov_reader` is the read-only role for the dashboard, the API and n8n:
  - SELECT on `governance` only, through one `for select` policy per table
  - sessions are read-only (`default_transaction_read_only = on`)
  - `statement_timeout` is 30 s and the connection limit is 10
- `gov_reader` was created without a password, so it cannot log in yet. To enable it:
  1. Create a password in PowerShell (hex, so it needs no URL encoding):

     ```powershell
     $b = New-Object byte[] 24; [System.Security.Cryptography.RandomNumberGenerator]::Create().GetBytes($b); -join ($b | ForEach-Object { $_.ToString("x2") })
     ```

  2. In the Supabase Dashboard, open the SQL Editor and run: `alter role gov_reader with password '<that value>';`
  3. In `.env`, set: `SUPABASE_DB_READONLY_URL=postgresql://gov_reader.<project_ref>:<that value>@aws-1-ap-southeast-1.pooler.supabase.com:5432/postgres`
- `gov_agent` (migration 0003) is the API's role: reads `governance` (not the migration/ETL logs, not `governance_ml`), inserts into the agent audit tables, updates only pending review decisions. Created without a password; see `docs/AGENTS.md`.
- The `service_role` key is not used anywhere.

## State after the first load (batch `etl_20261213T072600Z`)

- 440,000 rows in 18 tables, plus 100 file-log rows.
- Database size is 136 MB, against the free-tier limit of 500 MB.
- `verify`: 26 of 26 checks pass.
- Spot check: transaction dates, total order value and rating count match the parquet files exactly.

## Adding a change

Add a new file, `db\migrations\0004_<name>.sql`. Never edit an applied file: `migrate` detects the change and stops.
