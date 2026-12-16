"""Run the HTML dashboard:  scripts\\web.cmd   (binds WEB_HOST:WEB_PORT, default 127.0.0.1:8502)."""
from __future__ import annotations

import ipaddress
import os
import sys

from dotenv import load_dotenv

from src.db.conn import ROOT


def main() -> int:
    load_dotenv(ROOT / ".env")
    host = os.getenv("WEB_HOST", "127.0.0.1").strip() or "127.0.0.1"
    port = int(os.getenv("WEB_PORT", "8502"))
    try:
        loopback = host == "localhost" or ipaddress.ip_address(host).is_loopback
    except ValueError:
        loopback = False
    if not loopback and "--allow-remote" not in sys.argv:
        print(f"WEB_HOST={host} is not a loopback address. Put the dashboard behind a proxy instead, or pass "
              "--allow-remote if you really want that.")
        return 2
    import uvicorn

    from .server import create_app
    uvicorn.run(create_app(), host=host, port=port, log_level="info", proxy_headers=False, server_header=False)
    return 0


if __name__ == "__main__":
    sys.exit(main())
