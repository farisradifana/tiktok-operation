"""Copy the variables the VPS needs from .env to the clipboard, ready to paste into Coolify (run by the owner).

    .\\scripts\\vps_env.cmd

Prints variable names only, never values. The owner database URL (SUPABASE_DB_URL) is never copied.
"""
from __future__ import annotations

import secrets
import subprocess
import sys
from collections.abc import Mapping
from pathlib import Path

from dotenv import dotenv_values

ENV_FILE = Path(__file__).resolve().parent.parent / ".env"
REQUIRED = ("SUPABASE_DB_READONLY_URL", "SUPABASE_DB_AGENT_URL", "GOV_API_KEY", "GOV_REVIEWER_KEY", "GEMINI_API_KEY")
OPTIONAL = ("LLM_AGENT_KEY", "LLM_AGENT_MODEL", *(f"GEMINI_API_KEY_{i}" for i in range(1, 6)))
# Used only inside the container, so a new random value each time is fine and the local ones are not reused.
GENERATED = ("GOV_WEBHOOK_KEY",)


def build(env: Mapping[str, str | None]) -> tuple[dict[str, str], list[str]]:
    """The variables for Coolify, and the names of required ones that .env does not set."""
    out = {name: value for name in REQUIRED + OPTIONAL if (value := (env.get(name) or "").strip())}
    missing = [name for name in REQUIRED if name not in out]
    out.update({name: secrets.token_hex(32) for name in GENERATED})
    return out, missing


def coolify_text(values: Mapping[str, str]) -> str:
    """Text for Coolify's Developer view. The flags keep each value out of the image build and stop Coolify from
    expanding a $ inside it."""
    return "\n".join(f"# coolify: literal buildtime=false\n{name}={value}" for name, value in values.items())


def main() -> int:
    values, missing = build(dotenv_values(ENV_FILE))
    if missing:
        print("Nothing copied. Not set in .env: " + ", ".join(missing))
        return 1
    subprocess.run(["clip.exe"], input=coolify_text(values).encode("ascii"), check=True, timeout=10)
    print("Copied to the clipboard: " + ", ".join(values))
    print("Paste them in Coolify: the application > Environment Variables > Developer view > Production, then save.")
    print("Afterwards copy any other text, so the values do not stay in the clipboard.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
