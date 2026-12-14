"""Read-only inspection of the target database and post-load verification."""
from __future__ import annotations

from pathlib import Path

import pandas as pd
from psycopg2 import sql

from .conn import ROOT
from .load import TABLES


def inspect(conn) -> dict:
    """Inventory without changing anything (the session is read-only)."""
    q = {
        "server": "select current_setting('server_version')",
        "database": "select current_database()",
        "user": "select current_user",
        "size_mb": "select round(pg_database_size(current_database()) / 1024.0 / 1024, 1)",
    }
    out = {}
    with conn.cursor() as cur:
        for k, s in q.items():
            cur.execute(s)
            out[k] = cur.fetchone()[0]
        cur.execute("""select n.nspname, count(c.oid) filter (where c.relkind in ('r','p')) tables,
                              count(c.oid) filter (where c.relkind in ('v','m')) views
                       from pg_namespace n left join pg_class c on c.relnamespace = n.oid
                       where n.nspname not like 'pg\\_%' and n.nspname <> 'information_schema'
                       group by 1 order by 1""")
        out["schemas"] = cur.fetchall()
        cur.execute("select extname, extversion from pg_extension order by 1")
        out["extensions"] = cur.fetchall()
        cur.execute("select name, default_version from pg_available_extensions where name = 'vector'")
        out["vector_available"] = cur.fetchall()
        cur.execute("select rolname from pg_roles where rolname in ('gov_reader', 'anon', 'authenticated') order by 1")
        out["roles"] = [r[0] for r in cur.fetchall()]
    conn.rollback()
    return out


def verify(conn, data_dir: Path | None = None) -> list[tuple[str, bool, str]]:
    data_dir = data_dir or ROOT / "data"
    res: list[tuple[str, bool, str]] = []
    with conn.cursor() as cur:
        for rel, schema, table in TABLES:
            want = len(pd.read_parquet(data_dir / rel, columns=[]))
            cur.execute(sql.SQL("select count(*) from {}.{}").format(sql.Identifier(schema), sql.Identifier(table)))
            got = cur.fetchone()[0]
            res.append((f"rows {schema}.{table}", got == want, f"db {got:,} / parquet {want:,}"))
        cur.execute("""select n.nspname || '.' || c.relname from pg_class c join pg_namespace n on n.oid = c.relnamespace
                       where n.nspname in ('governance','governance_ml') and c.relkind = 'r' and not c.relrowsecurity""")
        no_rls = [r[0] for r in cur.fetchall()]
        res.append(("RLS enabled on every table", not no_rls, ", ".join(no_rls) or "all"))
        cur.execute("""select n.nspname || '.' || c.relname from pg_class c join pg_namespace n on n.oid = c.relnamespace
                       where n.nspname in ('governance','governance_ml') and c.relkind in ('r','v')""")
        rels = [r[0] for r in cur.fetchall()]
        for role in ("anon", "authenticated", "public"):
            cur.execute("select 1 from pg_roles where rolname = %s", (role,))
            if role != "public" and not cur.fetchone():
                continue
            leaks = []
            for r in rels:
                cur.execute("select has_table_privilege(%s, %s, 'select,insert,update,delete')", (role, r))
                if cur.fetchone()[0]:
                    leaks.append(r)
            res.append((f"{role} has no access", not leaks, ", ".join(leaks[:5]) or "none"))
        cur.execute("select 1 from pg_roles where rolname = 'gov_reader'")
        if cur.fetchone():
            can_read = all_ok = True
            for r in rels:
                cur.execute("select has_table_privilege('gov_reader', %s, 'select'), "
                            "has_table_privilege('gov_reader', %s, 'insert,update,delete,truncate')", (r, r))
                sel, write = cur.fetchone()
                if write:
                    all_ok = False
                if r.startswith("governance_ml.") and sel:
                    can_read = False
                if r.startswith("governance.") and r != "governance.schema_migrations" and not sel:
                    can_read = False
            res.append(("gov_reader cannot write", all_ok, ""))
            res.append(("gov_reader reads governance, not governance_ml", can_read, ""))
            cur.execute("select rolconfig from pg_roles where rolname = 'gov_reader'")
            cfg = cur.fetchone()[0] or []
            res.append(("gov_reader sessions are read-only", "default_transaction_read_only=on" in cfg, ", ".join(cfg)))
        else:
            res.append(("gov_reader exists", False, "missing"))
        cur.execute("select status, mode, etl_batch_id from governance.etl_load_log order by load_id desc limit 1")
        last = cur.fetchone()
        res.append(("last load completed", bool(last and last[0] == "completed"), str(last)))
    conn.rollback()
    return res
