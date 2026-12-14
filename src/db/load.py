"""Load ETL output (data/good-data, data/ml_holdout, ETL file log) into Postgres with COPY, in one transaction.

- First load into empty tables: mode "initial".
- Tables already hold data: refused unless --replace, which empties ONLY this project's data tables
  (listed in TABLES) and reloads them in the same transaction. Audit tables are never emptied.
- Identifiers come from the fixed TABLES list (psycopg2.sql.Identifier); values go through COPY, never string-built SQL.
"""
from __future__ import annotations

import io
import json
import time
from datetime import datetime, timezone
from pathlib import Path

import pandas as pd
from psycopg2 import sql

from .conn import ROOT

# (file under data/, schema, table) in foreign-key order
TABLES: list[tuple[str, str, str]] = [
    ("good-data/ref_violation_type.parquet", "governance", "ref_violation_type"),
    ("good-data/ref_sla_target.parquet", "governance", "ref_sla_target"),
    ("good-data/investigators.parquet", "governance", "investigators"),
    ("good-data/sellers.parquet", "governance", "sellers"),
    ("good-data/products.parquet", "governance", "products"),
    ("good-data/transactions.parquet", "governance", "transactions"),
    ("good-data/violations.parquet", "governance", "violations"),
    ("good-data/investigations.parquet", "governance", "investigations"),
    ("good-data/enforcement.parquet", "governance", "enforcement"),
    ("good-data/appeals.parquet", "governance", "appeals"),
    ("good-data/operational_events.parquet", "governance", "operational_events"),
    ("good-data/seller_kyc_checks.parquet", "governance", "seller_kyc_checks"),
    ("good-data/seller_watchlist.parquet", "governance", "seller_watchlist"),
    ("good-data/seller_notes.parquet", "governance", "seller_notes"),
    ("good-data/documents.parquet", "governance", "documents"),
    ("good-data/document_chunks.parquet", "governance", "document_chunks"),
    ("ml_holdout/ml_holdout_seller_labels.parquet", "governance_ml", "seller_labels"),
    ("ml_holdout/ml_holdout_violation_labels.parquet", "governance_ml", "violation_labels"),
]
SIZE_WARN_BYTES = 400 * 1024**2  # Supabase free tier limit is 500 MB


def _db_columns(cur, schema: str, table: str) -> dict[str, dict]:
    cur.execute("""select column_name, data_type, is_nullable = 'YES', column_default is not null or is_identity = 'YES'
                   from information_schema.columns where table_schema = %s and table_name = %s order by ordinal_position""",
                (schema, table))
    return {r[0]: {"type": r[1], "nullable": r[2], "has_default": r[3]} for r in cur.fetchall()}


def prepare(df: pd.DataFrame, cols: dict[str, dict], name: str) -> pd.DataFrame:
    """Match the frame to the table: every column must exist; required columns must be present; cast ints/bools."""
    unknown = [c for c in df.columns if c not in cols]
    if unknown:
        raise SystemExit(f"{name}: columns not in table: {unknown}")
    missing = [c for c, m in cols.items() if c not in df.columns and not m["nullable"] and not m["has_default"]]
    if missing:
        raise SystemExit(f"{name}: required table columns missing from data: {missing}")
    out = df.copy()
    for c in out.columns:
        t = cols[c]["type"]
        if t in ("integer", "bigint", "smallint"):
            out[c] = pd.to_numeric(out[c]).round().astype("Int64")
        elif t == "boolean":
            out[c] = out[c].map(lambda v: None if pd.isna(v) else bool(v))
    return out


def copy_frame(cur, schema: str, table: str, df: pd.DataFrame) -> int:
    buf = io.StringIO()
    df.to_csv(buf, index=False, header=False, date_format="%Y-%m-%d %H:%M:%S.%f")  # NaN -> empty -> NULL
    buf.seek(0)
    stmt = sql.SQL("copy {}.{} ({}) from stdin with (format csv)").format(
        sql.Identifier(schema), sql.Identifier(table), sql.SQL(", ").join(map(sql.Identifier, df.columns)))
    cur.copy_expert(stmt.as_string(cur), buf)
    return cur.rowcount


def load(conn, data_dir: Path | None = None, replace: bool = False) -> dict:
    data_dir = data_dir or ROOT / "data"
    reg = json.loads((data_dir / "etl_registry.json").read_text(encoding="utf-8"))
    batch = reg["etl_batch_id"]
    frames = {}
    for rel, schema, table in TABLES:
        df = pd.read_parquet(data_dir / rel)
        if "etl_batch_id" in df and len(df) and set(df["etl_batch_id"].unique()) != {batch}:
            raise SystemExit(f"{rel}: etl_batch_id does not match etl_registry.json ({batch}); rerun the ETL")
        frames[(schema, table)] = df
    log = pd.read_csv(data_dir / "etl_logs" / "etl_execution_log.csv")
    log = log[log["etl_batch_id"] == batch]

    started = datetime.now(timezone.utc)
    t0 = time.time()
    counts: dict[str, int] = {}
    with conn.cursor() as cur:
        existing = 0
        for _, schema, table in TABLES:
            cur.execute(sql.SQL("select exists (select 1 from {}.{})").format(sql.Identifier(schema), sql.Identifier(table)))
            existing += cur.fetchone()[0]
        if existing and not replace:
            conn.rollback()
            raise SystemExit(f"{existing} project table(s) already hold data. Rerun with --replace to reload batch {batch}.")
        mode = "replace" if existing else "initial"
        try:
            if existing:
                cur.execute(sql.SQL("truncate table {}").format(sql.SQL(", ").join(
                    sql.SQL("{}.{}").format(sql.Identifier(s), sql.Identifier(t)) for _, s, t in reversed(TABLES))))
            for _, schema, table in TABLES:
                df = prepare(frames[(schema, table)], _db_columns(cur, schema, table), f"{schema}.{table}")
                counts[f"{schema}.{table}"] = copy_frame(cur, schema, table, df)
                print(f"  {schema}.{table:24s} {counts[f'{schema}.{table}']:>8,} rows")
            flog = prepare(log, _db_columns(cur, "governance", "etl_file_log"), "governance.etl_file_log")
            cur.execute("delete from governance.etl_file_log where etl_batch_id = %s", (batch,))  # same batch reloaded
            copy_frame(cur, "governance", "etl_file_log", flog)
            cur.execute("insert into governance.etl_load_log (etl_batch_id, mode, status, table_counts, started_at) "
                        "values (%s, %s, 'completed', %s, %s)", (batch, mode, json.dumps(counts), started))
            conn.commit()
        except Exception:
            conn.rollback()
            with conn.cursor() as c2:
                c2.execute("insert into governance.etl_load_log (etl_batch_id, mode, status, table_counts, started_at) "
                           "values (%s, %s, 'failed', %s, %s)", (batch, mode, json.dumps(counts), started))
            conn.commit()
            raise
    with conn.cursor() as cur:
        cur.execute("select pg_database_size(current_database())")
        size = cur.fetchone()[0]
    conn.rollback()
    if size > SIZE_WARN_BYTES:
        print(f"WARNING: database size {size / 1024**2:.0f} MB is close to the 500 MB free-tier limit")
    return {"etl_batch_id": batch, "mode": mode, "counts": counts, "db_size_mb": round(size / 1024**2, 1),
            "seconds": round(time.time() - t0, 1)}
