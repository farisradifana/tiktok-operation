"""Data-quality report (Markdown for people, JSON for machines)."""
from __future__ import annotations

import json
from pathlib import Path

import pandas as pd


def _kv(d: dict, limit: int = 12) -> str:
    items = sorted(d.items(), key=lambda kv: -kv[1])[:limit]
    return ", ".join(f"{k} {v:,}" for k, v in items) or "-"


def write_report(summary: dict, exec_log: pd.DataFrame, out_dir: Path) -> Path:
    b = summary["etl_batch_id"]
    (out_dir / f"dq_report_{b}.json").write_text(json.dumps(summary, indent=2, default=str), encoding="utf-8")
    L = [f"# Data Quality Report - {b}", "",
         "Synthetic portfolio data (fictional). Generated automatically by the ETL.", "",
         f"- As-of date: {summary['as_of']}",
         f"- Files processed: {summary['files']} ({_kv(summary['files_by_status'])})",
         f"- Run time: {summary['seconds']} s", "",
         "## Entities", "",
         "| Entity | Extracted | Exact dup | Same-key dup | Conflicts | Rejected (validation) | Rejected (integrity) | Good |",
         "|---|---:|---:|---:|---:|---:|---:|---:|"]
    ents = {k: v for k, v in summary["entities"].items() if k != "documents"}
    for e, s in ents.items():
        L.append(f"| {e} | {s['extracted']:,} | {s['duplicates_exact']:,} | {s['duplicates_same_key']:,} | {s['conflicting_records']:,} "
                 f"| {s['rejected_validation'] - s['conflicting_records']:,} | {s['rejected_reconcile']:,} | {s['good']:,} |")
    d = summary["entities"].get("documents", {})
    L += ["", f"Documents: {d.get('good', 0)} extracted into {d.get('chunks', 0)} chunks ({_kv(d.get('by_type', {}))}).", "",
          "Conflicts are rejected for human review (different IDs for the same real-world record).", "",
          "## Rejection reasons and flags", ""]
    for e, s in ents.items():
        if s["reject_reasons"] or s["flags"]:
            L.append(f"**{e}**")
            L.append(f"- Rejected: {_kv(s['reject_reasons'])}")
            L.append(f"- Flagged (kept): {_kv(s['flags'])}")
            if s["null_rate"]:
                L.append("- Null rate: " + ", ".join(f"{c} {v:.1%}" for c, v in s["null_rate"].items()))
            L.append("")
    L += ["## Files needing attention", "", "| File | Status | Reason |", "|---|---|---|"]
    attn = exec_log[(exec_log["status"] != "loaded") | exec_log["format_mismatch"]]
    for r in attn.itertuples(index=False):
        L.append(f"| {r.file} | {r.status} | {r.message} |")
    L += ["", "## Rules applied", "",
          "- Exact duplicates are dropped. Same-key duplicates keep one record (source priority, then completeness); empty fields are filled from the other copies and flagged.",
          "- Rows missing a required field, with an unparseable or out-of-range value, or with an unknown code are rejected with a reason.",
          "- Orphan foreign keys are rejected, except a missing seller that can be taken from the product's owner (repaired and flagged).",
          "- Rejection cascades: a child row whose parent was rejected is rejected as an orphan.",
          "- Chronology problems and unknown investigators are flagged, not rejected.",
          "- Hold-out labels go to ml_holdout/ and are for model evaluation only."]
    p = out_dir / f"dq_report_{b}.md"
    p.write_text("\n".join(L) + "\n", encoding="utf-8")
    (out_dir / "dq_report_latest.md").write_text("\n".join(L) + "\n", encoding="utf-8")
    return p
