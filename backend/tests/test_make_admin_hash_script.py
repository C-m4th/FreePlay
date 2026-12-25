"""Unit tests for scripts/make_admin_hash.py hidden-prompt credential helper."""

from __future__ import annotations

import importlib.util
from pathlib import Path

import pytest

from app.core.security import verify_password

SCRIPT_PATH = Path(__file__).resolve().parents[2] / "scripts" / "make_admin_hash.py"


def _load_module():
    spec = importlib.util.spec_from_file_location("make_admin_hash", SCRIPT_PATH)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_make_admin_hash_rejects_short_password(capsys: pytest.CaptureFixture[str]) -> None:
    mod = _load_module()
    rc = mod.main(prompt_fn=lambda _msg: "short")
    assert rc == 1
    assert "at least 8 characters" in capsys.readouterr().err


def test_make_admin_hash_rejects_mismatch(capsys: pytest.CaptureFixture[str]) -> None:
    mod = _load_module()
    answers = iter(["StrongPass123!", "DifferentPass456!"])
    rc = mod.main(prompt_fn=lambda _msg: next(answers))
    assert rc == 1
    assert "did not match" in capsys.readouterr().err


def test_make_admin_hash_prints_valid_hash_without_echoing_password(
    capsys: pytest.CaptureFixture[str],
) -> None:
    mod = _load_module()
    secret_pw = "UniqueAdminPass#2026"
    answers = iter([secret_pw, secret_pw])
    rc = mod.main(prompt_fn=lambda _msg: next(answers))
    assert rc == 0

    out = capsys.readouterr().out
    assert secret_pw not in out
    assert "ADMIN_USERNAME=admin" in out
    assert "ADMIN_PASSWORD_HASH=" in out
    assert "JWT_SECRET_KEY=" in out

    hash_lines = [line.strip() for line in out.splitlines() if line.startswith("$argon2")]
    assert len(hash_lines) == 1
    assert verify_password(secret_pw, hash_lines[0]) is True
