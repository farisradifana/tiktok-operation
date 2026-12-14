"""CLI: python -m src.db {inspect | migrate [--apply] | load [--replace] | verify}

inspect  read-only inventory of the target database (changes nothing)
migrate  list pending migrations; --apply runs them (creates schemas governance/governance_ml and role gov_reader)
load     COPY ETL output into the tables; --replace reloads when they already hold data
verify   row counts vs parquet, RLS, role privileges, last load status (read-only)
"""
from __future__ import annotations

import argparse
import sys

from . import checks, load, migrate
from .conn import connect


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(prog="db", description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("inspect")
    m = sub.add_parser("migrate")
    m.add_argument("--apply", action="store_true")
    ld = sub.add_parser("load")
    ld.add_argument("--replace", action="store_true")
    sub.add_parser("verify")
    a = ap.parse_args(argv)

    if a.cmd == "inspect":
        conn = connect(readonly=True)
        r = checks.inspect(conn)
        print(f"server {r['server']} | database {r['database']} | user {r['user']} | size {r['size_mb']} MB")
        print("schemas (tables, views):")
        for name, t, v in r["schemas"]:
            print(f"  {name:28s} {t:4d} {v:4d}")
        print("extensions:", ", ".join(f"{n} {v}" for n, v in r["extensions"]))
        print("pgvector available:", bool(r["vector_available"]), "| roles present:", ", ".join(r["roles"]) or "-")
        return 0

    if a.cmd == "migrate":
        conn = connect(readonly=not a.apply)
        pending, problems = migrate.status(conn)
        for p in problems:
            print("PROBLEM:", p)
        if problems:
            return 2
        print("pending:", ", ".join(f.name for f in pending) or "none")
        if a.apply and pending:
            migrate.apply(conn, pending)
        elif pending:
            print("dry run: nothing changed. Rerun with --apply to execute.")
        return 0

    if a.cmd == "load":
        conn = connect()
        pending, problems = migrate.status(conn)
        if problems or pending:
            print("migrations not up to date; run: .\\scripts\\db.cmd migrate --apply")
            return 2
        r = load.load(conn, replace=a.replace)
        print(f"OK {r['mode']} load of {r['etl_batch_id']} in {r['seconds']}s; database size {r['db_size_mb']} MB")
        return 0

    conn = connect(readonly=True)
    res = checks.verify(conn)
    for name, ok, detail in res:
        print(f"{'PASS' if ok else 'FAIL'}  {name}  {detail}")
    failed = [n for n, ok, _ in res if not ok]
    print(f"{len(res) - len(failed)}/{len(res)} checks passed")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
