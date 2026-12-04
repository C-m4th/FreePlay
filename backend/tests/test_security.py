"""Tests for Argon2id password hashing, JWT issuance, and admin route guard."""

from datetime import timedelta
from typing import Annotated

import pytest
from fastapi import Depends, HTTPException
from fastapi.testclient import TestClient

from app.core.config import DEFAULT_JWT_PLACEHOLDER, Settings
from app.core.security import (
    authenticate_admin,
    create_access_token,
    decode_access_token,
    get_current_admin,
    hash_password,
    verify_password,
)
from app.main import create_app
from tests.conftest import TEST_ADMIN_PASSWORD


def test_argon2_hash_and_verify() -> None:
    """Argon2id hashing verifies valid passwords and safely rejects bad inputs."""
    hashed = hash_password("StrongExpoPass#2026")
    assert hashed != "StrongExpoPass#2026"
    assert verify_password("StrongExpoPass#2026", hashed) is True
    assert verify_password("wrong-password", hashed) is False
    assert verify_password("", hashed) is False
    assert verify_password("anything", "not-a-valid-argon2-hash") is False


def test_authenticate_admin(test_settings: Settings) -> None:
    """Admin authentication checks both username and Argon2id password hash."""
    assert authenticate_admin("admin", TEST_ADMIN_PASSWORD, test_settings) is True
    assert authenticate_admin("other", TEST_ADMIN_PASSWORD, test_settings) is False
    assert authenticate_admin("admin", "wrong-pass", test_settings) is False

    unconfigured = test_settings.model_copy(update={"admin_password_hash": ""})
    assert authenticate_admin("admin", TEST_ADMIN_PASSWORD, unconfigured) is False


def test_jwt_roundtrip_and_production_secret_guard(test_settings: Settings) -> None:
    """JWT tokens encode admin claims and block placeholder secrets in production."""
    token = create_access_token("admin", test_settings)
    payload = decode_access_token(token, test_settings)
    assert payload["sub"] == "admin"
    assert payload["role"] == "admin"

    prod_bad_settings = Settings(
        app_env="production",
        cors_origins="https://freeplay.example.com",
        jwt_secret_key=DEFAULT_JWT_PLACEHOLDER,
    )
    with pytest.raises(ValueError, match="default placeholder"):
        create_access_token("admin", prod_bad_settings)


def test_expired_and_tampered_jwt_raise_401(test_settings: Settings) -> None:
    """Expired or tampered tokens must fail decoding with HTTP 401."""
    expired_token = create_access_token(
        "admin",
        test_settings,
        expires_delta=timedelta(seconds=-5),
    )
    with pytest.raises(HTTPException) as expired_exc:
        decode_access_token(expired_token, test_settings)
    assert expired_exc.value.status_code == 401

    valid_token = create_access_token("admin", test_settings)
    tampered_token = f"{valid_token[:-4]}XXXX"
    with pytest.raises(HTTPException) as tampered_exc:
        decode_access_token(tampered_token, test_settings)
    assert tampered_exc.value.status_code == 401


def test_protected_endpoint_enforces_bearer_jwt(test_settings: Settings) -> None:
    """Routes using get_current_admin reject unauthenticated callers with 401."""
    app = create_app(custom_settings=test_settings)

    @app.get("/api/_test-protected")
    def _protected_probe(admin: Annotated[str, Depends(get_current_admin)]) -> dict[str, str]:
        return {"admin": admin}

    with TestClient(app) as local_client:
        no_auth = local_client.get("/api/_test-protected")
        assert no_auth.status_code == 401

        bad_auth = local_client.get(
            "/api/_test-protected",
            headers={"Authorization": "Bearer not.a.valid.jwt"},
        )
        assert bad_auth.status_code == 401

        token = create_access_token("admin", test_settings)
        ok_auth = local_client.get(
            "/api/_test-protected",
            headers={"Authorization": f"Bearer {token}"},
        )
        assert ok_auth.status_code == 200
        assert ok_auth.json() == {"admin": "admin"}
