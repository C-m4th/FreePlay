"""Admin password hashing (Argon2id) and JWT authentication helpers."""

import secrets
from datetime import UTC, datetime, timedelta
from typing import Annotated, Any

import jwt
from fastapi import Depends, HTTPException, status
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from pwdlib import PasswordHash

from app.core.config import DEFAULT_JWT_PLACEHOLDER, Settings, get_settings

JWT_ALGORITHM = "HS256"
_password_hasher = PasswordHash.recommended()
_bearer_scheme = HTTPBearer(auto_error=False)


def hash_password(plain_password: str) -> str:
    """Hash a plaintext password using Argon2id."""
    return _password_hasher.hash(plain_password)


def verify_password(plain_password: str, hashed_password: str) -> bool:
    """Verify a plaintext password against a stored Argon2id hash safely."""
    if not plain_password or not hashed_password:
        return False
    try:
        return _password_hasher.verify(plain_password, hashed_password)
    except Exception:
        return False


def authenticate_admin(username: str, password: str, settings: Settings) -> bool:
    """Validate admin credentials using constant-time username and Argon2 checks."""
    if not settings.admin_username or not settings.admin_password_hash:
        return False
    username_matches = secrets.compare_digest(username, settings.admin_username)
    password_matches = verify_password(password, settings.admin_password_hash)
    return username_matches and password_matches


def create_access_token(
    subject: str,
    settings: Settings,
    expires_delta: timedelta | None = None,
) -> str:
    """Issue a signed HS256 JWT token for an authenticated admin user."""
    secret = settings.jwt_secret_key.strip()
    if not secret:
        raise ValueError("JWT_SECRET_KEY must not be empty.")
    if settings.app_env.strip().lower() == "production" and secret == DEFAULT_JWT_PLACEHOLDER:
        raise ValueError("JWT_SECRET_KEY cannot use the default placeholder in production.")

    now = datetime.now(UTC)
    expire_at = now + (expires_delta or timedelta(minutes=settings.jwt_expire_minutes))
    payload: dict[str, Any] = {
        "sub": subject,
        "role": "admin",
        "iat": now,
        "exp": expire_at,
    }
    return jwt.encode(payload, secret, algorithm=JWT_ALGORITHM)


def decode_access_token(token: str, settings: Settings) -> dict[str, Any]:
    """Decode and validate an admin JWT token, raising 401 on any failure."""
    unauthorized = HTTPException(
        status_code=status.HTTP_401_UNAUTHORIZED,
        detail="Invalid or expired authentication token",
        headers={"WWW-Authenticate": "Bearer"},
    )
    secret = settings.jwt_secret_key.strip()
    if not secret:
        raise unauthorized

    try:
        payload = jwt.decode(token, secret, algorithms=[JWT_ALGORITHM])
    except jwt.PyJWTError as exc:
        raise unauthorized from exc

    if not payload.get("sub") or payload.get("role") != "admin":
        raise unauthorized
    return payload


def get_current_admin(
    credentials: Annotated[HTTPAuthorizationCredentials | None, Depends(_bearer_scheme)],
    settings: Annotated[Settings, Depends(get_settings)],
) -> str:
    """FastAPI dependency protecting admin-only endpoints with Bearer JWT auth."""
    if credentials is None or credentials.scheme.lower() != "bearer":
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Authentication credentials were not provided",
            headers={"WWW-Authenticate": "Bearer"},
        )
    payload = decode_access_token(credentials.credentials, settings)
    return str(payload["sub"])
