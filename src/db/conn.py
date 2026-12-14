"""Database connections. Credentials come only from .env / environment; they are never printed or logged."""
from __future__ import annotations

import os
from pathlib import Path

import psycopg2
from dotenv import load_dotenv

ROOT = Path(__file__).resolve().parents[2]


def _url(var: str) -> str:
    load_dotenv(ROOT / ".env")
    url = os.getenv(var, "").strip()
    if not url:
        raise SystemExit(f"{var} is not set. Add it to .env (see .env.example).")
    return url


def check_url(url: str, var: str) -> None:
    """Reject malformed URLs before libpq sees them: a malformed URL can make libpq echo part of the password."""
    rest = url.split("://", 1)[1] if "://" in url else ""
    netloc = rest.split("/", 1)[0]
    if not url.startswith(("postgresql://", "postgres://")):
        raise SystemExit(f"{var} must start with postgresql://")
    if netloc.count("@") != 1:
        raise SystemExit(f"{var} is malformed: the password contains a special character such as @ : / ? # that must be "
                         "percent-encoded (@ -> %40, : -> %3A, / -> %2F, ? -> %3F, # -> %23).")


def _scrub(msg: str, url: str) -> str:
    """Remove every piece of the URL's user-info from an error message."""
    userinfo = url.split("://", 1)[-1].split("/", 1)[0].rsplit("@", 1)[0]
    for part in {userinfo, *userinfo.split(":")}:
        if len(part) >= 3:
            msg = msg.replace(part, "***")
    return msg


def connect(var: str = "SUPABASE_DB_URL", readonly: bool = False):
    """Open a connection with TLS required, UTC session time zone and an application name for auditing."""
    url = _url(var)
    check_url(url, var)
    try:
        conn = psycopg2.connect(url, sslmode="require", connect_timeout=15, application_name="governance-cli")
    except psycopg2.OperationalError as exc:
        raise SystemExit(f"connection failed ({var}): {_scrub(str(exc).strip().splitlines()[0], url)}") from None
    conn.set_session(readonly=readonly, autocommit=False)
    with conn.cursor() as cur:
        cur.execute("set time zone 'UTC'")
        cur.execute("set statement_timeout = '10min'")
    conn.commit()
    return conn
