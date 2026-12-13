"""Shared pytest fixtures for isolated DB, settings, and FastAPI TestClient."""

import os
from collections.abc import Generator
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import Engine
from sqlalchemy.orm import Session, sessionmaker

from app.core.config import Settings
from app.core.db import create_db_engine, get_db, init_db
from app.core.security import hash_password
from app.main import create_app

TEST_ADMIN_PASSWORD = "Expo2026!TestPassword"
TEST_JWT_SECRET = "unit-test-jwt-secret-key-do-not-use-in-prod-9876543210"
FREEZE_UTC_ENV = "FREEPLAY_FREEZE_UTC"


@pytest.fixture(scope="session", autouse=True)
def freeze_clock_if_requested() -> Generator[None, None, None]:
    """Optionally freeze wall-clock time when FREEPLAY_FREEZE_UTC is set.

    Importing ``freezegun`` only inside this opt-in branch ensures pure runtime
    environments installed solely from ``requirements.txt`` execute ``pytest``
    without requiring dev-only packages, while importing ``app.main`` first lets
    Pydantic model schemas compile cleanly before ``freeze_time`` patches ``datetime``.
    """
    target = os.environ.get(FREEZE_UTC_ENV, "").strip()
    if not target:
        yield
        return

    try:
        from freezegun import freeze_time
    except ImportError as exc:
        raise pytest.UsageError(
            f"{FREEZE_UTC_ENV}={target!r} requires dev dependency 'freezegun' "
            "(pip install -r requirements-dev.txt)."
        ) from exc

    freezer = freeze_time(target, tick=True)
    freezer.start()
    try:
        yield
    finally:
        freezer.stop()


@pytest.fixture(scope="session")
def admin_password_hash() -> str:
    """Compute one Argon2id hash per test session to keep tests fast."""
    return hash_password(TEST_ADMIN_PASSWORD)


@pytest.fixture
def test_settings(tmp_path: Path, admin_password_hash: str) -> Settings:
    """Provide isolated per-test configuration with AI key omitted by default."""
    db_file = tmp_path / "test_freeplay.db"
    return Settings(
        _env_file=None,
        app_name="FreePlay-Test",
        app_env="testing",
        log_level="INFO",
        cors_origins="http://localhost:5173",
        database_url=f"sqlite:///{db_file.as_posix()}",
        admin_username="admin",
        admin_password_hash=admin_password_hash,
        jwt_secret_key=TEST_JWT_SECRET,
        jwt_expire_minutes=30,
        gemini_api_key=None,
        gemini_model=None,
    )


@pytest.fixture
def ai_settings(test_settings: Settings) -> Settings:
    """Settings with a fake Gemini key/model and a tiny timeout (never hits the network)."""
    return test_settings.model_copy(
        update={
            "gemini_api_key": "test-gemini-key-1234567890",
            "gemini_model": "gemini-test-model",
            "gemini_timeout_seconds": 0.05,
        }
    )


@pytest.fixture
def db_engine(test_settings: Settings) -> Generator[Engine, None, None]:
    """Create a fresh SQLite database and tables for each test."""
    test_engine = create_db_engine(test_settings.database_url)
    init_db(target_engine=test_engine)
    try:
        yield test_engine
    finally:
        test_engine.dispose()


@pytest.fixture
def db_session(db_engine: Engine) -> Generator[Session, None, None]:
    """Provide a SQLAlchemy session bound to the isolated test engine."""
    testing_session_local = sessionmaker(
        bind=db_engine,
        autoflush=False,
        autocommit=False,
        expire_on_commit=False,
    )
    session = testing_session_local()
    try:
        yield session
    finally:
        session.close()


@pytest.fixture
def client(
    test_settings: Settings,
    db_engine: Engine,
) -> Generator[TestClient, None, None]:
    """Provide a FastAPI TestClient wired to isolated test settings and DB."""
    testing_session_local = sessionmaker(
        bind=db_engine,
        autoflush=False,
        autocommit=False,
        expire_on_commit=False,
    )

    def _override_get_db() -> Generator[Session, None, None]:
        db = testing_session_local()
        try:
            yield db
        finally:
            db.close()

    application = create_app(custom_settings=test_settings, db_engine=db_engine)
    application.dependency_overrides[get_db] = _override_get_db

    with TestClient(application) as test_client:
        yield test_client
