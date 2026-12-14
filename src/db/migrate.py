"""Versioned SQL migrations for schema `governance`. Dry-run by default; --apply executes pending files.

Safety: refuses to run if schema `governance` already exists but was not created by these migrations,
and refuses if an applied migration file was edited afterwards (checksum mismatch).
"""
from __future__ import annotations

import hashlib
from pathlib import Path

from .conn import ROOT

MIGRATIONS = ROOT / "db" / "migrations"


def files() -> list[Path]:
    return sorted(MIGRATIONS.glob("*.sql"))


def checksum(p: Path) -> str:
    return hashlib.sha256(p.read_bytes().replace(b"\r\n", b"\n")).hexdigest()


def status(conn) -> tuple[list[Path], list[str]]:
    """Return (pending files, problems)."""
    with conn.cursor() as cur:
        cur.execute("select exists (select 1 from pg_namespace where nspname = 'governance')")
        schema = cur.fetchone()[0]
        cur.execute("select to_regclass('governance.schema_migrations') is not null")
        managed = cur.fetchone()[0]
        applied = {}
        if managed:
            cur.execute("select version, checksum from governance.schema_migrations")
            applied = dict(cur.fetchall())
    conn.rollback()
    problems = []
    if schema and not managed:
        problems.append("schema governance exists but has no governance.schema_migrations: not created by this project; refusing")
    pending = []
    for f in files():
        if f.stem in applied:
            if applied[f.stem] != checksum(f):
                problems.append(f"{f.name} was changed after it was applied (checksum mismatch); add a new migration instead")
        else:
            pending.append(f)
    return pending, problems


def apply(conn, pending: list[Path]) -> None:
    for f in pending:
        try:
            with conn.cursor() as cur:
                cur.execute(f.read_text(encoding="utf-8"))
                cur.execute("insert into governance.schema_migrations (version, checksum) values (%s, %s)", (f.stem, checksum(f)))
            conn.commit()
            print(f"applied {f.name}")
        except Exception:
            conn.rollback()
            print(f"FAILED {f.name}: rolled back, nothing from this file was kept")
            raise
