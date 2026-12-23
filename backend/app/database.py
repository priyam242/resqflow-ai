"""SQLAlchemy 2 database engine and session management.

Supports Neon PostgreSQL (direct and PgBouncer pooled URLs) in production
with psycopg3, SSL enforcement, pool recovery, and prepare_threshold=None,
plus seamless local SQLite when DATABASE_URL is empty. Does not open any
connection on import.
"""

from __future__ import annotations

from collections.abc import Generator
from functools import lru_cache

from sqlalchemy import Engine, create_engine
from sqlalchemy.orm import DeclarativeBase, Session, sessionmaker
from sqlalchemy.pool import StaticPool

from .config import get_settings

DEFAULT_SQLITE_URL = "sqlite:///./resqflow_local.db"


class Base(DeclarativeBase):
    """Base class for all ResQFlow AI SQLAlchemy 2 ORM models."""


def normalize_database_url(raw_url: str, *, app_env: str | None = None) -> str:
    """Normalize DATABASE_URL for SQLAlchemy 2 psycopg v3 or local SQLite."""
    env_name = (app_env if app_env is not None else get_settings().APP_ENV).strip().lower()
    cleaned = raw_url.strip()
    if not cleaned:
        if env_name == "production":
            raise RuntimeError("DATABASE_URL must be configured in production (SQLite fallback is disabled).")
        return DEFAULT_SQLITE_URL
    if env_name == "production" and cleaned.lower().startswith("sqlite:"):
        raise RuntimeError("SQLite DATABASE_URL is disallowed in production.")
    if cleaned.startswith("postgres://"):
        cleaned = "postgresql+psycopg://" + cleaned[len("postgres://") :]
    elif cleaned.startswith("postgresql://"):
        cleaned = "postgresql+psycopg://" + cleaned[len("postgresql://") :]

    if (
        cleaned.startswith("postgresql+psycopg://")
        and env_name == "production"
        and "sslmode=" not in cleaned
    ):
        separator = "&" if "?" in cleaned else "?"
        cleaned = f"{cleaned}{separator}sslmode=require"

    return cleaned


def create_db_engine(
    database_url: str | None = None,
    *,
    app_env: str | None = None,
) -> Engine:
    """Create a SQLAlchemy 2 Engine for SQLite or Neon/PostgreSQL."""
    resolved_url = normalize_database_url(
        database_url if database_url is not None else get_settings().DATABASE_URL,
        app_env=app_env,
    )
    if resolved_url.startswith("sqlite"):
        kwargs: dict[str, object] = {"connect_args": {"check_same_thread": False}}
        if resolved_url in {"sqlite://", "sqlite:///:memory:"}:
            kwargs["poolclass"] = StaticPool
        return create_engine(resolved_url, **kwargs)

    # prepare_threshold=None disables psycopg3 server-side prepared statements for
    # pooled Neon / PgBouncer connections; pool_pre_ping & pool_recycle recover stale
    # serverless idle SSL connections cleanly.
    return create_engine(
        resolved_url,
        pool_pre_ping=True,
        pool_recycle=300,
        pool_size=5,
        max_overflow=10,
        pool_timeout=30,
        connect_args={"prepare_threshold": None},
    )


@lru_cache
def get_engine() -> Engine:
    """Return cached default SQLAlchemy Engine based on current Settings."""
    return create_db_engine()


def get_session_factory(engine: Engine | None = None) -> sessionmaker[Session]:
    """Build a SQLAlchemy sessionmaker bound to the provided or default engine."""
    target_engine = engine or get_engine()
    return sessionmaker(bind=target_engine, autoflush=False, autocommit=False)


def init_db(engine: Engine | None = None) -> None:
    """Create all ORM tables if they do not exist."""
    from . import models  # noqa: F401  Ensure all ORM models are registered on Base.

    target_engine = engine or get_engine()
    Base.metadata.create_all(bind=target_engine)


def get_db_session() -> Generator[Session, None, None]:
    """FastAPI dependency yielding a database session and ensuring cleanup."""
    init_db()
    session_local = get_session_factory()
    db = session_local()
    try:
        yield db
    finally:
        db.close()
