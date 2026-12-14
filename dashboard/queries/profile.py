"""Live column profile of one governance table, composed with psycopg2.sql identifiers.

The table must be in the allow-list read from the catalog (governance base tables) and the column names come
from information_schema for that table, so no reader text becomes an identifier.
"""
from __future__ import annotations

from psycopg2 import sql

ORDERABLE = {"integer", "bigint", "smallint", "numeric", "double precision", "real", "date",
             "timestamp with time zone", "timestamp without time zone"}


def profile_query(table: str, columns: list[tuple[str, str]]) -> sql.Composed:
    """count, non-null and distinct counts per column; min/max for numeric and date columns."""
    parts = [sql.SQL("count(*) as n")]
    for i, (col, typ) in enumerate(columns):
        c = sql.Identifier(col)
        parts.append(sql.SQL("count({c}) as {a}").format(c=c, a=sql.Identifier(f"nn_{i}")))
        parts.append(sql.SQL("count(distinct {c}) as {a}").format(c=c, a=sql.Identifier(f"d_{i}")))
        if typ in ORDERABLE:
            parts.append(sql.SQL("min({c})::text as {a}").format(c=c, a=sql.Identifier(f"min_{i}")))
            parts.append(sql.SQL("max({c})::text as {a}").format(c=c, a=sql.Identifier(f"max_{i}")))
    return sql.SQL("select {cols} from {t}").format(cols=sql.SQL(", ").join(parts),
                                                    t=sql.Identifier("governance", table))
