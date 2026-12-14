"""CLI: python -m src.etl [--raw raw-data] [--data data] [--as-of YYYY-MM-DD] [--force]"""
from __future__ import annotations

import argparse
import logging
import os
import sys
from pathlib import Path

import pandas as pd

from .pipeline import run

ROOT = Path(__file__).resolve().parents[2]


def _abs(p: str) -> Path:
    return Path(p) if Path(p).is_absolute() else ROOT / p


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="Multi-format ETL: raw-data -> validated good-data")
    ap.add_argument("--raw", default=os.getenv("RAW_DATA_DIR", "raw-data"))
    ap.add_argument("--data", default=os.getenv("DATA_DIR", "data"))
    ap.add_argument("--as-of", default=os.getenv("ETL_AS_OF"), help="reference date for date range checks (default: today, UTC)")
    ap.add_argument("--force", action="store_true", help="rebuild even if no raw file changed")
    a = ap.parse_args(argv)
    data = _abs(a.data)
    (data / "etl_logs").mkdir(parents=True, exist_ok=True)
    logging.basicConfig(level=os.getenv("LOG_LEVEL", "INFO"), format="%(asctime)s %(levelname)s %(name)s: %(message)s",
                        handlers=[logging.StreamHandler(), logging.FileHandler(data / "etl_logs" / "etl_run.log", encoding="utf-8")])
    s = run(_abs(a.raw), data, pd.Timestamp(a.as_of) if a.as_of else None, a.force)
    if s["status"] == "unchanged":
        print(f"UNCHANGED: input identical to {s['etl_batch_id']}")
        return 0
    print(f"OK {s['etl_batch_id']}: {s['files']} files {s['files_by_status']} in {s['seconds']}s")
    for e, st in s["entities"].items():
        if e != "documents":
            print(f"  {e:28s} extracted={st['extracted']:>7,}  good={st['good']:>7,}  rejected={st['rejected_validation'] + st['rejected_reconcile']:>5,}")
    print(f"  documents: {s['entities']['documents']['good']} docs, {s['entities']['documents']['chunks']} chunks")
    print(f"report: {data / 'data_quality_reports' / 'dq_report_latest.md'}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
