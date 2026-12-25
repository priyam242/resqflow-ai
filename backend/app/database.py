"""SQLAlchemy 2 database engine, session management, and schema compatibility checks.

Supports Neon / standard PostgreSQL (direct and PgBouncer pooled URLs) in
production with psycopg3, SSL enforcement, pool recovery, and
prepare_threshold=None, plus local SQLite only in non-production modes.
Production startup verifies schema compatibility read-only instead of running
implicit DDL or altering tables at request time.
"""

from __future__ import annotations

from collections.abc import Generator
from functools import lru_cache
import threading
from typing import Any

from sqlalchemy import Engine, create_engine, inspect, text
from sqlalchemy.engine import make_url
from sqlalchemy.orm import DeclarativeBase, Session, sessionmaker
from sqlalchemy.pool import StaticPool

from .config import get_settings

DEFAULT_SQLITE_URL = "sqlite:///./resqflow_local.db"

REQUIRED_ALEMBIC_HEAD = "20261224_02"
COMPATIBLE_ALEMBIC_REVISIONS = {"20261224_01", "20261224_02"}

REQUIRED_TABLES: tuple[str, ...] = (
    "shipments",
    "shipment_timeline_events",
    "conversations",
    "messages",
    "tms_idempotency_records",
    "approved_patterns",
    "pattern_candidates",
    "brand_configs",
    "integration_health_records",
)

REQUIRED_CONVERSATION_COLUMNS: tuple[str, ...] = (
    "preferred_language",
    "last_meaningful_language",
    "context_json",
    "state_version",
    "proposal_version",
)

REQUIRED_IDEMPOTENCY_COLUMNS: tuple[str, ...] = (
    "execution_state",
    "lease_owner",
    "lease_expires_at",
    "proposal_version",
)

_INIT_LOCK = threading.RLock()
_INITIALIZED_LOCAL_ENGINE_IDS: set[int] = set()


class Base(DeclarativeBase):
    """Base class for all ResQFlow AI SQLAlchemy 2 ORM models."""


def normalize_database_url(raw_url: str, *, app_env: str | None = None) -> str:
    """Normalize DATABASE_URL for SQLAlchemy 2 psycopg v3 or local SQLite."""
    env_name = (app_env if app_env is not None else get_settings().APP_ENV).strip().lower()
    cleaned = raw_url.strip()
    if not cleaned:
        if env_name == "production":
            raise RuntimeError(
                "DATABASE_URL must be configured in production (SQLite fallback is disabled)."
            )
        return DEFAULT_SQLITE_URL
    if env_name == "production" and cleaned.lower().startswith("sqlite:"):
        raise RuntimeError("SQLite DATABASE_URL is disallowed in production.")
    if cleaned.startswith("postgres://"):
        cleaned = "postgresql+psycopg://" + cleaned[len("postgres://") :]
    elif cleaned.startswith("postgresql://"):
        cleaned = "postgresql+psycopg://" + cleaned[len("postgresql://") :]

    # Validate structural syntax early without logging credentials.
    make_url(cleaned)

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
    """Create a SQLAlchemy 2 Engine for SQLite or PostgreSQL."""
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
        connect_args={"prepare_threshold": None, "connect_timeout": 10},
    )


@lru_cache
def get_engine() -> Engine:
    """Return cached default SQLAlchemy Engine based on current Settings."""
    return create_db_engine()


def get_session_factory(engine: Engine | None = None) -> sessionmaker[Session]:
    """Build a SQLAlchemy sessionmaker bound to the provided or default engine."""
    target_engine = engine or get_engine()
    return sessionmaker(bind=target_engine, autoflush=False, autocommit=False)


def verify_production_schema_compatibility(
    target_engine: Engine | None = None,
    *,
    require_head: bool = True,
) -> dict[str, Any]:
    """Read-only compatibility verification ensuring Alembic migrations have been applied."""
    eng = target_engine or get_engine()
    if eng.dialect.name == "postgresql":
        with eng.connect() as conn:
            table_rows = conn.execute(
                text(
                    "SELECT tablename FROM pg_tables "
                    "WHERE schemaname = current_schema()"
                )
            ).fetchall()
            existing_tables = {str(r[0]) for r in table_rows if r and r[0]}
            col_rows = conn.execute(
                text(
                    "SELECT table_name, column_name FROM information_schema.columns "
                    "WHERE table_schema = current_schema() "
                    "AND table_name IN ('conversations', 'tms_idempotency_records')"
                )
            ).fetchall()
            cols_by_table: dict[str, set[str]] = {}
            for tbl, col in col_rows:
                cols_by_table.setdefault(str(tbl), set()).add(str(col))
            applied_revisions: list[str] = []
            if "alembic_version" in existing_tables:
                rev_rows = conn.execute(text("SELECT version_num FROM alembic_version")).fetchall()
                applied_revisions = [str(r[0]) for r in rev_rows if r and r[0]]
        missing_tables = [t for t in REQUIRED_TABLES if t not in existing_tables]
        missing_columns = []
        if "conversations" in existing_tables:
            conv_cols = cols_by_table.get("conversations", set())
            for col in REQUIRED_CONVERSATION_COLUMNS:
                if col not in conv_cols:
                    missing_columns.append(f"conversations.{col}")
        if "tms_idempotency_records" in existing_tables:
            idem_cols = cols_by_table.get("tms_idempotency_records", set())
            for col in REQUIRED_IDEMPOTENCY_COLUMNS:
                if col not in idem_cols:
                    missing_columns.append(f"tms_idempotency_records.{col}")
    else:
        inspector = inspect(eng)
        existing_tables = set(inspector.get_table_names())
        missing_tables = [t for t in REQUIRED_TABLES if t not in existing_tables]

        missing_columns = []
        if "conversations" in existing_tables:
            conv_cols = {c["name"] for c in inspector.get_columns("conversations")}
            for col in REQUIRED_CONVERSATION_COLUMNS:
                if col not in conv_cols:
                    missing_columns.append(f"conversations.{col}")
        if "tms_idempotency_records" in existing_tables:
            idem_cols = {c["name"] for c in inspector.get_columns("tms_idempotency_records")}
            for col in REQUIRED_IDEMPOTENCY_COLUMNS:
                if col not in idem_cols:
                    missing_columns.append(f"tms_idempotency_records.{col}")

        applied_revisions = []
        if "alembic_version" in existing_tables:
            with eng.connect() as conn:
                rows = conn.execute(text("SELECT version_num FROM alembic_version")).fetchall()
                applied_revisions = [str(r[0]) for r in rows if r and r[0]]

    issues: list[str] = []
    if missing_tables:
        issues.append(f"missing tables: {', '.join(missing_tables)}")
    if missing_columns:
        issues.append(f"missing columns: {', '.join(missing_columns)}")
    if "alembic_version" not in existing_tables or not applied_revisions:
        issues.append("alembic_version has no applied migration revision")
    elif require_head and REQUIRED_ALEMBIC_HEAD not in applied_revisions:
        issues.append(
            f"database revision {applied_revisions} is behind required head '{REQUIRED_ALEMBIC_HEAD}'"
        )
    elif not any(rev in COMPATIBLE_ALEMBIC_REVISIONS for rev in applied_revisions):
        issues.append(f"unrecognized alembic revision(s): {applied_revisions}")

    if issues:
        raise RuntimeError(
            "Database schema is incompatible with production startup ("
            + "; ".join(issues)
            + "). Run 'alembic -c backend/alembic.ini upgrade head' before starting the application."
        )

    return {
        "compatible": True,
        "dialect": eng.dialect.name,
        "applied_revisions": applied_revisions,
    }


def _ensure_additive_phase8_columns(target_engine: Engine) -> None:
    """Safely apply backward-compatible Phase 8 columns on local/test databases."""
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


def backfill_historical_phase8_data(connection: Any) -> dict[str, int]:
    """Deterministically and idempotently backfill historical execution & language rows."""
    inspector = inspect(connection)
    idem_updated = 0
    conv_lang_updated = 0

    if inspector.has_table("tms_idempotency_records"):
        cols = {c["name"] for c in inspector.get_columns("tms_idempotency_records")}
        if {"status", "attempt_count", "execution_state"}.issubset(cols):
            res1 = connection.execute(
                text(
                    "UPDATE tms_idempotency_records "
                    "SET execution_state = 'SUCCEEDED', lease_owner = NULL, lease_expires_at = NULL "
                    "WHERE status IN ('succeeded', 'reconciled') AND execution_state <> 'SUCCEEDED'"
                )
            )
            res2 = connection.execute(
                text(
                    "UPDATE tms_idempotency_records "
                    "SET execution_state = 'PERMANENT_FAILURE', lease_owner = NULL, lease_expires_at = NULL "
                    "WHERE status = 'failed_permanent' AND execution_state <> 'PERMANENT_FAILURE'"
                )
            )
            res3 = connection.execute(
                text(
                    "UPDATE tms_idempotency_records "
                    "SET execution_state = 'RECONCILING' "
                    "WHERE status = 'pending' AND attempt_count >= 1 AND execution_state = 'PENDING'"
                )
            )
            res4 = connection.execute(
                text(
                    "UPDATE tms_idempotency_records "
                    "SET execution_state = 'UNKNOWN_OUTCOME' "
                    "WHERE status NOT IN ('pending', 'succeeded', 'reconciled', 'failed_permanent') "
                    "AND execution_state = 'PENDING'"
                )
            )
            idem_updated = (
                int(res1.rowcount or 0)
                + int(res2.rowcount or 0)
                + int(res3.rowcount or 0)
                + int(res4.rowcount or 0)
            )

    if inspector.has_table("conversations"):
        c_cols = {c["name"] for c in inspector.get_columns("conversations")}
        if {"language", "preferred_language", "last_meaningful_language"}.issubset(c_cols):
            r_lang = connection.execute(
                text(
                    "UPDATE conversations "
                    "SET preferred_language = COALESCE(preferred_language, language), "
                    "last_meaningful_language = COALESCE(last_meaningful_language, language) "
                    "WHERE language IN ('en', 'hi', 'hinglish', 'ta') "
                    "AND (preferred_language IS NULL OR last_meaningful_language IS NULL)"
                )
            )
            conv_lang_updated = int(r_lang.rowcount or 0)

    return {"idempotency_backfilled": idem_updated, "conversation_languages_backfilled": conv_lang_updated}


def init_db(engine: Engine | None = None) -> None:
    """Initialize local/test schema OR strictly verify schema read-only in production.

    In APP_ENV=production against the default database, this NEVER executes DDL
    (create_all or ALTER TABLE) and instead runs read-only Alembic schema verification.
    """
    from . import models  # noqa: F401  Ensure all ORM models are registered on Base.

    env_name = get_settings().APP_ENV.strip().lower()
    if engine is None and env_name == "production":
        verify_production_schema_compatibility(get_engine())
        return

    target_engine = engine or get_engine()
    if env_name == "production" and target_engine.dialect.name == "postgresql":
        verify_production_schema_compatibility(target_engine)
        return

    Base.metadata.create_all(bind=target_engine)
    _ensure_additive_phase8_columns(target_engine)
    with target_engine.begin() as conn:
        backfill_historical_phase8_data(conn)
    with _INIT_LOCK:
        _INITIALIZED_LOCAL_ENGINE_IDS.add(id(target_engine))


def _ensure_local_initialized() -> None:
    """Initialize non-production local SQLite engine once instead of every request."""
    env_name = get_settings().APP_ENV.strip().lower()
    target_engine = get_engine()
    if env_name == "production":
        return
    if id(target_engine) in _INITIALIZED_LOCAL_ENGINE_IDS:
        return
    with _INIT_LOCK:
        if id(target_engine) not in _INITIALIZED_LOCAL_ENGINE_IDS:
            init_db(target_engine)


def get_db_session() -> Generator[Session, None, None]:
    """FastAPI dependency yielding a database session and ensuring cleanup."""
    _ensure_local_initialized()
    session_local = get_session_factory()
    db = session_local()
    try:
        yield db
    finally:
        db.close()
