"""Cached access to the named queries. Pages call load(name, filters) and never see SQL or connections."""
from __future__ import annotations

import pandas as pd
import streamlit as st

from dashboard.filters import Filters
from dashboard.queries import sql
from dashboard.queries.db import DataUnavailable, ReadPool

__all__ = ["DataUnavailable", "load", "load_by", "options", "profile", "read", "semantic"]


@st.cache_resource(show_spinner=False)
def _pool() -> ReadPool:
    return ReadPool()


def read(sql_text: str, params: dict) -> pd.DataFrame:
    """Uncached read with a fixed SQL text from this package (the Ask the agents question limit)."""
    return _pool().query(sql_text, params)


def run(name: str, params: dict) -> pd.DataFrame:
    """Uncached execution of a named query; tests replace this function."""
    if name not in sql.QUERIES:
        raise KeyError(name)
    return _pool().query(sql.QUERIES[name], params)


@st.cache_data(ttl="10m", max_entries=512, show_spinner=False)
def _cached(name: str, params: dict) -> pd.DataFrame:
    return run(name, params)


def load(name: str, f: Filters, **extra) -> pd.DataFrame:
    """Run a named query with the global filters plus drill-down keys (already validated by the caller)."""
    return _cached(name, {**f.params(), **extra}).copy()


def load_by(name: str, **params) -> pd.DataFrame:
    """Run a named query that takes only its own keys (seller drill-downs, catalog queries)."""
    return _cached(name, params).copy()


@st.cache_data(ttl="10m", max_entries=128, show_spinner=False)
def semantic(base: str, metric: str, dim: str, params: dict) -> pd.DataFrame:
    """Semantic-layer query: keys are checked against the allow-list inside build()."""
    from dashboard.metrics.semantic import build

    return _pool().query(build(base, metric, dim), params)


@st.cache_data(ttl="1h", max_entries=32, show_spinner=False)
def profile(table: str) -> pd.DataFrame:
    """Column profile of an allow-listed governance base table: one row per column."""
    from dashboard.queries.profile import profile_query

    tables = run("TABLE_ROWS", {})
    if table not in set(tables.loc[tables["kind"] == "table", "table_name"]):
        raise KeyError(table)
    cols = run("TABLE_COLUMNS", {})
    cols = cols[cols["table_name"] == table].sort_values("ordinal_position")
    spec = list(zip(cols["column_name"], cols["data_type"], strict=True))
    r = _pool().query(profile_query(table, spec)).iloc[0]
    n = int(r["n"])
    rows = []
    for i, (col, typ) in enumerate(spec):
        nn = int(r[f"nn_{i}"])
        rows.append({"column": col, "type": typ, "null_share": (n - nn) / n if n else None,
                     "distinct": int(r[f"d_{i}"]), "min": r.get(f"min_{i}"), "max": r.get(f"max_{i}")})
    return pd.DataFrame(rows).assign(rows=n)


@st.cache_data(ttl="1h", show_spinner=False)
def options() -> dict:
    row = run("OPTIONS", {}).iloc[0].to_dict()
    for k in ("cats", "vtypes", "inv_status", "teams"):
        row[k] = list(row[k] or [])
    return row
