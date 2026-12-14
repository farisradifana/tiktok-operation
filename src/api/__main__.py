"""Run the governance API:  scripts\\api.cmd   (binds API_HOST:API_PORT, default 127.0.0.1:8800)."""
from __future__ import annotations

import ipaddress
import os
import sys

from dotenv import load_dotenv

from src.db.conn import ROOT


def main() -> int:
    load_dotenv(ROOT / ".env")
    host = os.getenv("API_HOST", "127.0.0.1").strip() or "127.0.0.1"
    port = int(os.getenv("API_PORT", "8800"))
    try:
        loopback = host == "localhost" or ipaddress.ip_address(host).is_loopback
    except ValueError:
        loopback = False
    if not loopback and "--allow-remote" not in sys.argv:
        print(f"API_HOST={host} is not a loopback address. The API is meant for local n8n only; "
              "pass --allow-remote if you really want that.")
        return 2
    import uvicorn

    from .app import create_app
    try:
        app = create_app()
    except RuntimeError as exc:
        print(exc)
        return 2
    uvicorn.run(app, host=host, port=port, log_level="info", access_log=False)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
