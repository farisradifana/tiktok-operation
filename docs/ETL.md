# ETL (Phase 3)

Turns the 100 mixed-format files in `raw-data\` into validated, deduplicated tables in `data\good-data\`.
Everything is synthetic and fictional. `raw-data\` is read-only to the ETL: the tests confirm that file hashes do not change.

## Run

```powershell
.\scripts\run_etl.cmd --as-of 2026-12-12
```

```powershell
.\scripts\run_etl.cmd --force --as-of 2026-12-12
```

- `--as-of`: the reference date for "date in the future" checks. Default: `ETL_AS_OF` env var, else today (UTC). The synthetic data ends on 2026-12-12.
- `--force`: rebuild even if no raw file changed. Without it, a run whose file hashes and as-of date match `data\etl_registry.json` prints `UNCHANGED` and writes nothing.
- `--raw` / `--data`: other folders (default `raw-data` / `data`, or env `RAW_DATA_DIR` / `DATA_DIR`).
- Run time: about 35 s for the full set.

## Flow

```
classify -> copy to classified/<format>/ -> route -> extract -> standardise -> dedup -> validate -> reconcile -> write
```

| Step | Module | What it does |
|---|---|---|
| Classify | `src/etl/classify.py` | Detects the real format from content: magic bytes (PDF, zip/docx/xlsx, OLE2 xls), then text sniffing (xml, html, json, jsonl, eml, sql, csv, txt). Marks files that are empty, corrupted, encrypted, image-only or unsupported, and an extension that disagrees with the content. |
| Route | `src/etl/extract.py` (`SOURCES`) | File-name pattern plus accepted formats decide the handler. An unknown file in a document format goes to document extraction. Anything else is quarantined. |
| Extract | `src/etl/extract.py` | One handler per source maps source columns to the canonical columns of an entity and keeps `source_file` and `source_ref` (sheet/row, line, XML node, PDF page). SQL dumps are parsed as text and never executed. XML goes through `defusedxml`. |
| Standardise | `src/etl/normalize.py`, `clean.py` | IDs (`s-00025` to `S00025`), dates (ISO, epoch s/ms, RFC-822, `Mar 01, 2026`, day-first or month-first slashes per source, time zones to naive UTC), money (`$1,234.50`, `USD 12.50`, `12,50`), categories (aliases to 10 canonical names), enums (lower snake case). |
| Dedup | `clean.py` | 1) exact duplicates dropped. 2) same key, different values: one survivor (source priority, then most complete, then clean name); its empty fields are filled from the other copies and flagged. 3) same real-world record under two IDs (investigations: same violation and start time): the lowest ID is kept and the other is rejected as `conflicting_duplicate_record`. |
| Validate | `src/etl/schemas.py` (pandera) | Required fields, ID formats, allowed values, ranges (order value > 0, rating 1 to 5, hours >= 0), dates between 2015-01-01 and as-of + 1 day. Lazy validation: every failing row is rejected with all its reasons. |
| Reconcile | `clean.py` | Foreign keys in dependency order, so rejections cascade. Orphans are rejected. A missing seller on a transaction or violation is taken from the product owner (repaired and flagged). Chronology problems and unknown investigators are flagged, not rejected. A seller with no verification status gets the latest KYC vendor result. |
| Documents | `src/etl/documents.py` | Text from PDF, DOCX, HTML, TXT and EML. Adds doc type, title, date, email headers, a check for the "FICTIONAL" banner, and referenced codes (policies, SOPs, incidents, seller/case/appeal/enforcement IDs). Splits text into chunks of up to 1,200 characters with 200 overlap, for retrieval later. |

## Outputs (`data\`, owned by the ETL and rebuilt on each run)

| Path | Content |
|---|---|
| `classified\<format>\` | Copy of every raw file, grouped by detected format |
| `good-data\<entity>.parquet` | Canonical columns + `dq_flags` + `source_file`, `source_ref`, `etl_batch_id` |
| `good-data\documents.parquet`, `document_chunks.parquet` | Document records and text chunks |
| `rejected\<entity>.parquet` | Rejected rows, values kept as text, with `reject_reason` (`;`-separated) |
| `duplicates\<entity>.parquet` | Removed duplicates, with kind, kept record and differing columns |
| `ml_holdout\*.parquet` | Ground-truth labels. Only for model evaluation, never used as features |
| `quarantine\` + `quarantine_log.csv` | Files that cannot be processed safely, with the reason |
| `etl_logs\etl_execution_log.csv` | One row per file per run (appended): format, condition, handler, status, row counts, timing, message |
| `etl_logs\etl_run.log` | Run log |
| `data_quality_reports\dq_report_<batch>.md/.json`, `dq_report_latest.md` | Data quality report |
| `etl_registry.json` | File hashes of the last run (used to skip unchanged input) |

## Result on the current raw data (as-of 2026-12-12)

100 files: 93 loaded, 4 quarantined, 2 archived, 1 empty.

| Entity | Extracted | Duplicates removed | Rejected | Good | Generator truth |
|---|---:|---:|---:|---:|---:|
| sellers | 10,412 | 412 | 0 | 10,000 | 10,000 |
| products | 50,415 | 415 | 0 | 50,000 | 50,000 |
| transactions | 202,347 | 2,347 | 615 | 199,385 | 200,000 |
| violations | 30,290 | 290 | 38 | 29,962 | 30,000 |
| investigations | 25,276 | 201 | 103 | 24,972 | 25,000 |
| enforcement | 20,200 | 200 | 23 | 19,977 | 20,000 |
| appeals | 5,040 | 40 | 5 | 4,995 | 5,000 |
| operational_events | 50,495 | 500 | 5 | 49,995 | 50,000 |

Checked against the generator's clean tables: no invented IDs, and every missing ID is in `rejected\` with a reason. Values that differ from the truth are the injected noise: values left blank in the source, unknown investigators, and enforcement rows without a violation link. Seller names differ only where the generator added trailing spaces, which the ETL strips.

Quarantined files:

| File | Reason |
|---|---|
| `investigation_export_corrupted.xlsx` | Damaged zip container |
| `legacy_case_archive.dat` | Unknown binary format |
| `restricted_audit_report.pdf` | Password-protected. No password handling by design |
| `scanned_moderation_notice.pdf` | Image-only and needs OCR. Tesseract is not installed. If it is installed, the ETL runs OCR on the next run. |

Archived and not loaded: `transaction_anomaly_report.csv` and `weekly_governance_report_*.xlsx`. They are summaries derived from source data, and the project recomputes those metrics. Skipped: `upload_template_empty.csv` (header only).

Format mismatches handled by content detection: `seller_notes.txt` is CSV, and `seller_watchlist_vendor.xls` is an HTML table.

## Security notes

- The SQL dump is tokenised with a regex. Only single-statement `INSERT ... VALUES` lines are accepted, and nothing is sent to a database.
- XML parsing uses `defusedxml`, which blocks entity expansion and external entities. A test covers this.
- Document text is data. Later stages (RAG and agents) must keep treating retrieved chunks as untrusted input.
- No credentials are used or needed in Phase 3.

## Tests

`tests\test_etl.py` covers the normalisers, the SQL parser, the XML hardening, the classifier, and an end-to-end run on a 2 % generated dataset. The end-to-end test checks files, quarantine, IDs against truth, values, enums, referential integrity, conflicts, hold-out separation, documents, the report and the unchanged-input skip.

```powershell
.\scripts\test.cmd
```
