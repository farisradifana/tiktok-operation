"""Database layer tests that need no database: migration content, loader mapping, URL safety.
The live checks (row counts, RLS, privileges) run with: .\\scripts\\db.cmd verify
"""
from __future__ import annotations

import re

import pandas as pd
import pytest

from src.db.conn import _scrub, check_url
from src.db.load import TABLES, prepare
from src.db.migrate import checksum, files

SQL = files()[0].read_text(encoding="utf-8")
CREATED = re.findall(r"create table (governance(?:_ml)?)\.(\w+)", SQL)


def _ddl_columns(schema: str, table: str) -> dict[str, dict]:
    body = re.search(rf"create table {schema}\.{table} \((.*?)\n\);", SQL, re.S).group(1)
    body = re.sub(r"--[^\n]*", "", body)  # SQL comments
    body = re.sub(r"\(.*?\)", "", body.replace("\n", " "))  # drop check(...) / numeric(...) contents
    cols = {}
    for part in body.split(","):
        toks = part.split()
        if not toks or toks[0] in ("primary", "unique", "foreign", "check", "constraint"):
            continue
        name, typ = toks[0], toks[1] if len(toks) > 1 else "text"
        cols[name] = {"type": {"bigint": "bigint", "integer": "integer", "boolean": "boolean"}.get(typ, typ),
                      "nullable": "not null" not in part and "primary key" not in part,
                      "has_default": "default" in part or "identity" in part}
    return cols


def test_migration_scope_is_project_schemas_only():
    targets = set(re.findall(r"(?:table|view|schema|index on)\s+([a-z_]+)\.", SQL))
    assert targets <= {"governance", "governance_ml"}
    assert not re.search(r"\b(drop|truncate)\b", SQL, re.I)
    assert "public." not in SQL


def test_rls_and_reader_role_in_migration():
    assert "enable row level security" in SQL and "for select to gov_reader" in SQL
    assert "default_transaction_read_only = on" in SQL
    assert "password" not in SQL.split("create role")[1].split(";")[0]  # role created without a password
    assert not re.search(r"grant\s+\w+.*governance_ml.*to gov_reader", SQL)
    assert "security_invoker = true" in SQL


def test_every_loaded_table_exists_in_migration():
    assert {(s, t) for _, s, t in TABLES} <= set(CREATED)


def test_parquet_columns_match_tables():
    from pathlib import Path

    data = Path("data")
    if not (data / "etl_registry.json").exists():
        pytest.fail("run the ETL first: .\\scripts\\run_etl.cmd")
    for rel, schema, table in TABLES:
        df = pd.read_parquet(data / rel).head(50)
        out = prepare(df, _ddl_columns(schema, table), f"{schema}.{table}")  # raises SystemExit on mismatch
        assert len(out) == len(df)


def test_prepare_rejects_unknown_and_missing_columns():
    cols = {"a": {"type": "integer", "nullable": False, "has_default": False},
            "b": {"type": "boolean", "nullable": True, "has_default": False}}
    out = prepare(pd.DataFrame({"a": [1.0, 2.0], "b": [1, 0]}), cols, "t")
    assert out["a"].tolist() == [1, 2] and out["b"].tolist() == [True, False]
    with pytest.raises(SystemExit):
        prepare(pd.DataFrame({"a": [1], "zzz": [1]}), cols, "t")
    with pytest.raises(SystemExit):
        prepare(pd.DataFrame({"b": [1]}), cols, "t")


def test_url_with_unencoded_password_char_is_rejected_without_echo(capsys):
    with pytest.raises(SystemExit) as e:
        check_url("postgresql://postgres.ref:abc@def@host:5432/postgres", "X")
    assert "def" not in str(e.value) and "abc" not in str(e.value)
    check_url("postgresql://postgres.ref:abc%40def@host:5432/postgres", "X")


def test_error_messages_are_scrubbed():
    msg = _scrub('password authentication failed for user "postgres.ref" (hunter22)', "postgresql://postgres.ref:hunter22@h/db")
    assert "hunter22" not in msg and "postgres.ref" not in msg


def test_checksum_ignores_line_endings(tmp_path):
    a, b = tmp_path / "a.sql", tmp_path / "b.sql"
    a.write_bytes(b"select 1;\nselect 2;\n")
    b.write_bytes(b"select 1;\r\nselect 2;\r\n")
    assert checksum(a) == checksum(b)
