"""Secure interactive local .env initializer for ResQFlow AI development.

Never prints secrets to stdout, never overwrites an existing .env file, and
never hardcodes production credentials in application code.
"""

from __future__ import annotations

import getpass
import os
import secrets
import stat
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
ENV_EXAMPLE = REPO_ROOT / ".env.example"
ENV_FILE = REPO_ROOT / ".env"


def _set_env_line(lines: list[str], key: str, value: str) -> list[str]:
    updated: list[str] = []
    replaced = False
    for line in lines:
        if line.startswith(f"{key}="):
            updated.append(f"{key}={value}")
            replaced = True
        else:
            updated.append(line)
    if not replaced:
        updated.append(f"{key}={value}")
    return updated


def main(*, interactive: bool = True) -> int:
    if ENV_FILE.exists():
        print(".env already exists; refusing to overwrite existing local configuration.")
        return 1
    if not ENV_EXAMPLE.is_file():
        print("Error: .env.example not found at repository root.")
        return 1

    print("Initializing local development .env from .env.example (secrets will not be echoed).")
    if interactive:
        try:
            ops_user = input("OPS_USERNAME [ops-admin]: ").strip() or "ops-admin"
        except EOFError:
            ops_user = "ops-admin"
        try:
            ops_pass = getpass.getpass("OPS_PASSWORD (>= 8 chars, hidden; leave blank to generate random): ").strip()
        except EOFError:
            ops_pass = ""
    else:
        ops_user = sys.stdin.readline().strip() or "ops-admin"
        ops_pass = sys.stdin.readline().strip()
    if not ops_pass:
        ops_pass = secrets.token_urlsafe(12)
        print("Generated random local OPS_PASSWORD and saved directly into .env (not printed).")
    elif len(ops_pass) < 8:
        print("Error: OPS_PASSWORD must be at least 8 characters.")
        return 2

    lines = ENV_EXAMPLE.read_text(encoding="utf-8").splitlines()
    lines = _set_env_line(lines, "APP_SECRET_KEY", secrets.token_urlsafe(32))
    lines = _set_env_line(lines, "OPS_USERNAME", ops_user)
    lines = _set_env_line(lines, "OPS_PASSWORD", ops_pass)

    ENV_FILE.write_text("\n".join(lines) + "\n", encoding="utf-8")
    try:
        os.chmod(ENV_FILE, stat.S_IRUSR | stat.S_IWUSR)
    except OSError:
        pass

    print("Created .env cleanly with randomized APP_SECRET_KEY and Operations Console credentials.")
    print("Keep .env local (excluded by .gitignore); never commit or print it.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(interactive=sys.stdin.isatty()))
