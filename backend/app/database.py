"""SQLAlchemy 2 database engine and session management.

Supports Neon PostgreSQL (direct and PgBouncer pooled URLs) in production
with psycopg3, SSL enforcement, pool recovery, and prepare_threshold=None,
plus seamless local SQLite when DATABASE_URL is empty. Does not open any
connection on import.
"""

from __future__ import annotations

from collections.abc import Generator
from functools import lru_cache

from sqlalchemy import Engine, create_engine, inspect, text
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


def _ensure_additive_phase8_columns(target_engine: Engine) -> None:
    """Safely apply backward-compatible Phase 8 columns on pre-existing databases."""
    inspector = inspect(target_engine)
    dialect = target_engine.dialect.name
    json_type = "JSONB" if dialect == "postgresql" else "JSON"
    ts_type = "TIMESTAMPTZ" if dialect == "postgresql" else "DATETIME"
    additions: dict[str, list[tuple[str, str]]] = {
        "conversations": [
            ("preferred_language", "VARCHAR(16)"),
            ("last_meaningful_language", "VARCHAR(16)"),
            ("context_json", json_type),
            ("state_version", "INTEGER NOT NULL DEFAULT 1"),
            ("proposal_version", "INTEGER NOT NULL DEFAULT 0"),
        ],
        "tms_idempotency_records": [
            ("execution_state", "VARCHAR(32) NOT NULL DEFAULT 'PENDING'"),
            ("lease_owner", "VARCHAR(64)"),
            ("lease_expires_at", ts_type),
            ("proposal_version", "INTEGER NOT NULL DEFAULT 0"),
        ],
    }
    with target_engine.begin() as conn:
        for table_name, cols in additions.items():
            if not inspector.has_table(table_name):
                continue
            existing = {c["name"] for c in inspector.get_columns(table_name)}
            for col_name, col_sql in cols:
                if col_name not in existing:
                    if dialect == "postgresql":
                        conn.execute(text(f"ALTER TABLE {table_name} ADD COLUMN IF NOT EXISTS {col_name} {col_sql}"))
                    else:
                        conn.execute(text(f"ALTER TABLE {table_name} ADD COLUMN {col_name} {col_sql}"))


def init_db(engine: Engine | None = None) -> None:
    """Create all ORM tables if they do not exist and ensure additive Phase 8 columns."""
    from . import models  # noqa: F401  Ensure all ORM models are registered on Base.

    target_engine = engine or get_engine()
    Base.metadata.create_all(bind=target_engine)
    _ensure_additive_phase8_columns(target_engine)


def get_db_session() -> Generator[Session, None, None]:
    """FastAPI dependency yielding a database session and ensuring cleanup."""
    init_db()
    session_local = get_session_factory()
    db = session_local()
    try:
        yield db
    finally:
        db.close()
