# Synthetic Data Generation (Phase 2)

Everything here is synthetic and fictional. No TikTok data, policies or systems are used or represented.

## How to run

```powershell
.\scripts\generate_data.cmd --force
```

- Output: every source file goes into **one flat folder**, `raw-data\` (no subfolders). Sorting into folders is the ETL's job (Phase 3).
- `--force` deletes the existing files in the output folder first. Without it the generator refuses to overwrite.
- Options: `--seed` (default 20261213), `--scale` (default 1.0 = 390,000 clean records), `--out`, `--manifest`.
- Manifest: `data\generator_manifest.json` (outside `raw-data\`). It lists the clean counts, every file and its size, and the noise injected per file. Phase 3 tests use it to check the ETL.
- Runtime: about 40 seconds at full scale. Output: 100 files, about 53 MB.

## Clean record counts (scale 1.0)

| Entity | Records | Written to (source files) |
|---|---|---|
| sellers | 10,000 | `seller_master.xlsx` (97%), `seller_onboarding_legacy.xls` (3% only-here + 3% overlap), `seller_verification.csv` (KYC status) |
| products | 50,000 | `product_listing.json` (85%, nested by shop), `product_catalog_legacy.xls` (15%) |
| transactions | 200,000 | `transactions_2025Q1.csv` … `transactions_2026Q4.csv`, `payments_backfill_2026-06.sql` (INSERT dump; partly overlaps the CSV) |
| violations | 30,000 | `violation_detection_log.csv` (ml_model / rule_engine / user_report), `manual_review_findings.xlsx` (manual_review), `brand_protection_violation_report.pdf` (brand_report, PDF table) |
| investigations | 25,000 | `investigation_case_tracker.xlsx` (one sheet per quarter), `investigator_roster.csv` (60 investigators) |
| enforcement | 20,000 | `enforcement_history.xml` |
| appeals | 5,000 | `appeals_case_export.html` (+ appeal e-mails as documents) |
| operational_events | 50,000 | `operational_events_stream.jsonl` |
| **total** | **390,000** | raw rows are slightly higher because of injected duplicates |

Hold-out labels (for ML evaluation only, never used as features): `ml_holdout_seller_labels.csv` (hidden seller archetype), `ml_holdout_violation_labels.csv` (whether a violation is truly a violation, and the decision channel).

## Simulation model and assumptions

- Calendar: activity from 2025-01-01 to the as-of date 2026-12-12. Sellers registered 2022-01-01 to 2026-10-31.
- Hidden seller archetypes: normal 82%, risky 12%, fraud ring 3%, repeat offender 3%. Behaviour is drawn from the archetype: refund rate, chargebacks, rating, violation rate (×1 / ×6 / ×10 / ×15), risky listing text. `S00025` is a fixed repeat offender for demos.
- Ground truth is independent of rules: each violation has a hidden `is_true` drawn from the archetype and detection source. Reviewers make errors (3–12% per investigator), so some true violations are dismissed and some false flags are confirmed. ML models can therefore be evaluated against labels that are not rule-generated scores.
- Platform growth: transactions and violations follow a linear growth timeline. Mega-sale days (11.11, 12.12) carry 3% of transactions.
- A transaction or violation only uses products already listed at that time. Fraud-ring sellers (registered in 2026) trade in short bursts with inflated orders and chargebacks.
- `transaction_frequency` = number of transactions by the same seller on the same calendar day (velocity signal).
- Investigation SLA (active case hours): critical 24, high 48, medium 72, low 120. `sla_status` for open cases is `pending` or `breached` by elapsed time.
- Enforcement ladder: warning → listing_removal → product_restriction → fund_hold → temporary_suspension → permanent_ban. The step comes from severity, +1 at ≥4 prior actions, +1 at ≥10. Some violations get a second, stacked action.
- Appeals are more likely for wrongful and severe actions. An overturned appeal sets the enforcement to `reversed`.
- Operational events: automation adoption grows over the period (automatable processes: about 15% → 55% automated). Automated work is faster and has fewer errors.
- Currency: all amounts are USD in the clean data. Some exports show `$`, `USD`, or comma decimals.

### Built-in storylines (for RCA and dashboard)

1. **POL-2026-10 claim-keyword rule (from 15 Oct 2026)**: more `misleading_description` flags in Beauty & Health from `rule_engine`, with a high false-positive rate, so more dismissals and more overturned appeals. Documents: `policy_update_2026.txt`, `operational_incident_report_INC-2026-034.docx`, `rca_appeal_reversal_spike_2026-11.pdf`.
2. **Reviewer capacity shortfall (from 1 Oct 2026)**: case start lag ×2.5, case hours ×1.4, appeal review ×1.8, more SLA breaches. Documents: `INC-2026-031`, `rca_investigation_backlog_2026-Q4.docx`.
3. **Four slow investigators** (case hours ×1.8), for investigator-performance analysis.
4. **Fraud ring** of new 2026 shops with order bursts, refunds and chargebacks.

## Injected data-quality issues (counted in the manifest)

| Issue | Where |
|---|---|
| Exact and near duplicates (about 1%) | almost every structured file; near duplicates change case or whitespace |
| Cross-source overlap | SQL backfill vs Q2-2026 CSV; legacy XLS vs master XLSX |
| Mixed date formats | epoch (2025Q1), `dd/mm/yyyy HH:MM` (2025Q3), ISO, `MM/DD/YYYY` text cells, `Mar 01, 2026`, RFC-822 in XML, epoch-ms in JSONL |
| Invalid dates | `2026-02-30`, `N/A`, `00/00/0000`, `TBD`, `31/13/2025`, `1970-01-01` |
| Missing values | location, account age, KYC status, product price/description, payment status, product_id, investigator, appeal reason, violation ref in XML |
| Naming variants | category spellings (`FASHION`, `Beauty and Personal Care`, `F&B`), ID forms (`s-00025`, `S-00025`, padded), upper-case status |
| Currency formats | `$1,234.50`, `USD 12.50`, `12,50` (semicolon CSV) |
| Invalid values | negative amounts / hours, orphan foreign keys |
| Conflicting records | 0.3% of investigations duplicated with the opposite outcome |
| Malformed lines | about 1 in 10,000 JSONL lines truncated |

## Edge-case files

| File | Case |
|---|---|
| `scanned_moderation_notice.pdf` | image-only PDF, needs OCR |
| `restricted_audit_report.pdf` | password-protected PDF. Test-fixture password `portfolio-demo` (not a secret) |
| `investigation_export_corrupted.xlsx` | truncated (corrupted) workbook |
| `legacy_case_archive.dat` | unsupported proprietary format |
| `seller_watchlist_vendor.xls` | HTML table with an `.xls` extension (content sniffing) |
| `seller_notes.txt` | CSV content with a `.txt` extension |
| `upload_template_empty.csv` | header only, no rows (empty dataset) |

## Documents (unstructured)

- Fictional policies and SOPs (each carries the "FICTIONAL DOCUMENT" banner): FP-IP-02, FP-PROH-01, FP-LIST-03, FP-INT (PRICE-04 / REV-05 / TXN-06), FP-SAFE-07, FP-CAT-08, SOP-MOD-01, FP-ENF-09, SOP-APL-02, SOP-INV-03, POL-2026-10.
- Data-driven reports: 6 seller investigation reports (including S00025, a fraud-ring shop and a false-positive case), monthly governance reports (Oct and Nov 2026), product moderation reports, 5 weekly operations reports, operational SLA report, 3 incident reports, 2 RCA documents, a weekly governance workbook, a transaction anomaly report, a reviewer feedback log.
- E-mails: 20 seller appeals plus some decision replies (threaded through In-Reply-To), and 8 internal team e-mails.
- All e-mail domains use `.example` (reserved, not real).

## Limitations

- Distributions are plausible assumptions, not calibrated to any real marketplace.
- Seller and product names are combinatorial and may repeat, as real shop names do.
- Some document figures (for example "+18% complaints") are narrative, not computed. Every table inside documents is computed from the data.
- Device, IP and payment-instrument linkage is not simulated.
