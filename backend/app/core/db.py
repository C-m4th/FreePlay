"""SQLAlchemy 2.x database engine, session dependency, and initialization."""

from collections.abc import Generator
from contextlib import contextmanager
from datetime import UTC, datetime

from sqlalchemy import DateTime, Dialect, Engine, TypeDecorator, create_engine, event
from sqlalchemy.orm import DeclarativeBase, Session, sessionmaker

from app.core.config import get_settings


class Base(DeclarativeBase):
    """Declarative base shared by all FreePlay ORM models."""


class UTCDateTime(TypeDecorator[datetime]):
    """Store UTC datetimes uniformly across SQLite and MySQL.

    SQLite strips timezone offsets when storing DateTime columns, so binding naive
    UTC values on SQLite guarantees accurate lexicographical comparisons while
    always rehydrating timezone-aware UTC ``datetime`` instances in Python.
    """

    impl = DateTime(timezone=True)
    cache_ok = True

    def process_bind_param(
        self,
        value: datetime | None,
        dialect: Dialect,
    ) -> datetime | None:
        if value is None:
            return None
        utc_value = value.replace(tzinfo=UTC) if value.tzinfo is None else value.astimezone(UTC)
        if dialect.name == "sqlite":
            return utc_value.replace(tzinfo=None)
        return utc_value

    def process_result_value(
        self,
        value: datetime | None,
        dialect: Dialect,
    ) -> datetime | None:
        if value is None:
            return None
        if value.tzinfo is None:
            return value.replace(tzinfo=UTC)
        return value.astimezone(UTC)


def create_db_engine(database_url: str) -> Engine:
    """Create a configured SQLAlchemy engine for SQLite or MySQL.

    - SQLite requires `check_same_thread=False` for FastAPI's threadpool and
      an explicit `PRAGMA foreign_keys=ON` listener so cascades behave like MySQL.
    - Non-SQLite engines (e.g., MySQL) enable `pool_pre_ping` to drop stale sockets.
    """
    if database_url.startswith("sqlite"):
        db_engine = create_engine(
            database_url,
            connect_args={"check_same_thread": False},
        )

        @event.listens_for(db_engine, "connect")
        def _set_sqlite_pragma(dbapi_connection, _connection_record) -> None:
            cursor = dbapi_connection.cursor()
            cursor.execute("PRAGMA foreign_keys=ON")
            cursor.close()

        return db_engine

    return create_engine(
        database_url,
        pool_pre_ping=True,
        pool_recycle=3600,
    )


def create_session_factory(target_engine: Engine) -> sessionmaker[Session]:
    """Create a configured sessionmaker bound to the target SQLAlchemy engine."""
    return sessionmaker(
        bind=target_engine,
        autoflush=False,
        autocommit=False,
        expire_on_commit=False,
    )


_default_settings = get_settings()
engine: Engine = create_db_engine(_default_settings.database_url)
SessionLocal = create_session_factory(engine)


@contextmanager
def session_scope(
    session_factory: sessionmaker[Session] | None = None,
) -> Generator[Session, None, None]:
    """Provide a transactional SQLAlchemy session scope for background jobs and CLI."""
    factory = session_factory or SessionLocal
    db = factory()
    try:
        yield db
        db.commit()
    except Exception:
        db.rollback()
        raise
    finally:
        db.close()


def get_db() -> Generator[Session, None, None]:
    """Yield a scoped SQLAlchemy session and close it deterministically."""
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()


def init_db(target_engine: Engine | None = None) -> None:
    """Create all declared database tables deterministically.

    For the academic MVP, `Base.metadata.create_all` ensures zero-friction setup
    on clean SQLite or MySQL databases. Because all models register on
    `Base.metadata`, Alembic migrations can be introduced later without rewriting models.
    """
    # Import models inside init_db so metadata is populated before create_all.
    import app.models  # noqa: F401

    Base.metadata.create_all(bind=target_engine or engine)
