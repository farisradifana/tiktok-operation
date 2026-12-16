"""Read-only data access for the HTML dashboard, without Streamlit.

Same rules as dashboard/queries/loaders.py: gov_reader only, fixed SQL texts from dashboard/queries/sql.py, values
as bound parameters, semantic-layer and profile queries built only from allow-listed parts. Results are cached in
memory for a few minutes; callers get a copy, so a page can never change a cached frame.
"""
from __future__ import annotations

import threading
import time
from collections import OrderedDict
from typing import Callable

import pandas as pd

from dashboard.queries import sql
from dashboard.queries.db import DataUnavailable, ReadPool

__all__ = ["DataUnavailable", "Store"]


class TTLCache:
    """Small thread-safe LRU cache with a time limit per entry."""

    def __init__(self, ttl_s: float, size: int):
        self.ttl, self.size = ttl_s, size
        self._d: OrderedDict = OrderedDict()
        self._lock = threading.Lock()

    def get(self, key, make: Callable):
        now = time.monotonic()
        with self._lock:
            hit = self._d.get(key)
            if hit and hit[0] > now:
                self._d.move_to_end(key)
                return hit[1]
        value = make()  # outside the lock: a slow query must not block other requests
        with self._lock:
            self._d[key] = (now + self.ttl, value)
            self._d.move_to_end(key)
            while len(self._d) > self.size:
                self._d.popitem(last=False)
        return value

    def clear(self) -> None:
        with self._lock:
            self._d.clear()


def _freeze(params: dict) -> tuple:
    return tuple(sorted((k, tuple(v) if isinstance(v, list) else v) for k, v in params.items()))


class Store:
    """Named queries for the HTML pages. `runner(name, params)` can be replaced in tests."""

    def __init__(self, pool: ReadPool | None = None, runner: Callable | None = None, ttl_s: float = 600):
        self._pool = pool
        self._runner = runner
        self._cache = TTLCache(ttl_s, 512)
        self._slow = TTLCache(3600, 64)

    @property
    def pool(self) -> ReadPool:
        if self._pool is None:
            self._pool = ReadPool()
        return self._pool

    def run(self, name: str, params: dict) -> pd.DataFrame:
        if self._runner is not None:
            return self._runner(name, params)
        if name not in sql.QUERIES:
            raise KeyError(name)
        return self.pool.query(sql.QUERIES[name], params)

    def query(self, name: str, params: dict) -> pd.DataFrame:
        return self._cache.get(("q", name, _freeze(params)), lambda: self.run(name, params)).copy()

    def read(self, sql_text: str, params: dict) -> pd.DataFrame:
        """Uncached read with a fixed SQL text from this package (the Ask the agents question limit)."""
        if self._runner is not None:
            return self._runner(sql_text, params)
        return self.pool.query(sql_text, params)

    def semantic(self, base: str, metric: str, dim: str, params: dict) -> pd.DataFrame:
        from dashboard.metrics.semantic import build

        def make():
            text = build(base, metric, dim)  # raises KeyError for anything outside the allow-list
            return self._runner("SEMANTIC", params) if self._runner else self.pool.query(text, params)
        return self._cache.get(("s", base, metric, dim, _freeze(params)), make).copy()

    def profile(self, table: str) -> pd.DataFrame:
        """Column profile of an allow-listed governance base table: one row per column."""
        from dashboard.queries.profile import profile_query

        def make():
            tables = self.query("TABLE_ROWS", {})
            if table not in set(tables.loc[tables["kind"] == "table", "table_name"]):
                raise KeyError(table)
            cols = self.query("TABLE_COLUMNS", {})
            cols = cols[cols["table_name"] == table].sort_values("ordinal_position")
            spec = list(zip(cols["column_name"], cols["data_type"], strict=True))
            r = (self._runner("PROFILE", {"table": table}) if self._runner
                 else self.pool.query(profile_query(table, spec))).iloc[0]
            n = int(r["n"])
            rows = []
            for i, (col, typ) in enumerate(spec):
                nn = int(r[f"nn_{i}"])
                rows.append({"column": col, "type": typ, "null_share": (n - nn) / n if n else None,
                             "distinct": int(r[f"d_{i}"]), "min": r.get(f"min_{i}"), "max": r.get(f"max_{i}")})
            return pd.DataFrame(rows).assign(rows=n)
        return self._slow.get(("p", table), make).copy()

    def options(self) -> dict:
        def make():
            row = self.run("OPTIONS", {}).iloc[0].to_dict()
            for k in ("cats", "vtypes", "inv_status", "teams"):
                row[k] = list(row[k] or [])
            return row
        return dict(self._slow.get(("options",), make))

    def clear(self) -> None:
        self._cache.clear()
        self._slow.clear()
