"""Read-only data access for the dashboard.

Connects only as gov_reader (SUPABASE_DB_READONLY_URL) in a read-only session with a 30 s statement timeout.
SQL text is fixed (dashboard/queries/sql.py); values travel only as bound parameters. Errors are logged by type,
never with SQL text, parameters or connection details.
"""
from __future__ import annotations

import logging
import queue
import threading
from typing import Any, Callable

import pandas as pd
import psycopg2
import psycopg2.extensions as ext

from src.db.conn import connect

log = logging.getLogger("dashboard.db")

_DEC2FLOAT = ext.new_type(ext.DECIMAL.values, "DEC2FLOAT", lambda v, c: float(v) if v is not None else None)


class DataUnavailable(RuntimeError):
    """The database could not answer: not configured, unreachable, or the query failed."""


def reader_connection():
    """One gov_reader connection: read-only, UTC, governance search path, short timeout, numerics as float."""
    conn = connect("SUPABASE_DB_READONLY_URL", readonly=True)
    ext.register_type(_DEC2FLOAT, conn)
    with conn.cursor() as cur:
        cur.execute("set statement_timeout = '30s'")
        cur.execute("set search_path = governance")
    conn.commit()
    return conn


class ReadPool:
    """Small thread-safe pool; Streamlit runs sessions and parallel fragments on several threads."""

    def __init__(self, factory: Callable = reader_connection, size: int = 4):
        self._factory, self._q = factory, queue.LifoQueue(maxsize=size)
        self._lock = threading.Lock()

    def _get(self):
        try:
            conn = self._q.get_nowait()
            if not conn.closed:
                return conn
        except queue.Empty:
            pass
        try:
            return self._factory()
        except SystemExit as exc:  # connect() reports configuration and connection errors as SystemExit
            # connect() builds these messages without credentials (src/db/conn.py _scrub), so they are safe to log.
            log.error("database connection failed: %s", exc)
            raise DataUnavailable("database unavailable") from None

    def _put(self, conn) -> None:
        if conn.closed:
            return
        try:
            conn.rollback()
            self._q.put_nowait(conn)
        except (queue.Full, psycopg2.Error):
            conn.close()

    def query(self, sql: Any, params: dict | None = None) -> pd.DataFrame:
        conn = self._get()
        try:
            with conn.cursor() as cur:
                cur.execute(sql, params or {})
                cols = [d[0] for d in cur.description]
                rows = cur.fetchall()
            return pd.DataFrame(rows, columns=cols)
        except psycopg2.Error as exc:
            log.error("query failed: %s", type(exc).__name__)
            conn.close()
            raise DataUnavailable("query failed") from None
        finally:
            self._put(conn)
