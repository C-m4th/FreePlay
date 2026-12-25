"""Interactive helper to generate an Argon2id ADMIN_PASSWORD_HASH safely.

Prompts with hidden input (never echoes the password or puts it in shell history)
and prints the exact backend/.env variables to configure.
"""

from __future__ import annotations

import getpass
import sys
from collections.abc import Callable, Sequence
from pathlib import Path

MIN_PASSWORD_LENGTH = 8
REPO_ROOT = Path(__file__).resolve().parent.parent
BACKEND_DIR = REPO_ROOT / "backend"
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from app.core.security import hash_password


def main(
    argv: Sequence[str] | None = None,
    *,
    prompt_fn: Callable[[str], str] = getpass.getpass,
) -> int:
    """Prompt twice for an admin password and print its Argon2id hash + .env instructions."""
    _ = argv
    password = prompt_fn("Enter new admin password: ")
    if len(password) < MIN_PASSWORD_LENGTH:
        print(
            f"ERROR: Password must be at least {MIN_PASSWORD_LENGTH} characters long.",
            file=sys.stderr,
        )
        return 1

    confirm = prompt_fn("Confirm admin password: ")
    if password != confirm:
        print("ERROR: Passwords did not match.", file=sys.stderr)
        return 1

    hashed = hash_password(password)
    print()
    print("Generated Argon2id hash (keep this private; do NOT commit backend/.env):")
    print(hashed)
    print()
    print("Set these variables in backend/.env:")
    print("  ADMIN_USERNAME=admin")
    print(f"  ADMIN_PASSWORD_HASH='{hashed}'")
    print("  JWT_SECRET_KEY=<run: python -c \"import secrets; print(secrets.token_hex(32))\">")
    print()
    print("Note: Single quotes prevent '$' expansion in shells that interpret '$'.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
