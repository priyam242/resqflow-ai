"""Alembic migration environment for ResQFlow AI (CWD-independent & fail-closed)."""
from __future__ import annotations

import logging
import os

from alembic import context
from sqlalchemy import create_engine, pool
from sqlalchemy.engine import make_url

from app import models  # noqa: F401
from app.config import get_settings
from app.database import Base, normalize_database_url

logger = logging.getLogger("alembic.env")
config = context.config
target_metadata = Base.metadata


def _sanitize_target_url(url_str: str) -> str:
    """Return dialect://host:port/db without leaking username, password, or query tokens."""
    try:
        parsed = make_url(url_str)
        if parsed.drivername.startswith("sqlite"):
            return f"{parsed.drivername}:///{parsed.database or ''}"
        host = parsed.host or "unknown"
        port = f":{parsed.port}" if parsed.port else ""
        db_name = parsed.database or ""
        ssl_mode = parsed.query.get("sslmode") if parsed.query else None
        suffix = f"?sslmode={ssl_mode}" if ssl_mode else ""
        return f"{parsed.drivername}://{host}{port}/{db_name}{suffix}"
    except Exception:
        return "<unparseable-database-target>"


def _resolve_target_url() -> str:
    """Resolve database URL cleanly from explicit test override or application settings."""
    explicit_opt = (config.get_main_option("sqlalchemy.url") or "").strip()
    env_override = (os.environ.get("ALEMBIC_DATABASE_URL") or "").strip()
    if explicit_opt:
        raw_url = explicit_opt
        app_env = (os.environ.get("APP_ENV") or "development").strip().lower()
    elif env_override:
        raw_url = env_override
        app_env = (os.environ.get("APP_ENV") or "development").strip().lower()
    else:
        get_settings.cache_clear()
        settings = get_settings()
        raw_url = settings.DATABASE_URL
        app_env = settings.APP_ENV
    return normalize_database_url(raw_url, app_env=app_env)


def run_migrations_offline() -> None:
    url = _resolve_target_url()
    logger.info("Running offline migrations targeting %s", _sanitize_target_url(url))
    context.configure(url=url, target_metadata=target_metadata, literal_binds=True)
    with context.begin_transaction():
        context.run_migrations()


def run_migrations_online() -> None:
    url = _resolve_target_url()
    logger.info("Running online migrations targeting %s", _sanitize_target_url(url))
    connect_args: dict[str, object] = {}
    if url.startswith("postgresql+psycopg://"):
        connect_args["prepare_threshold"] = None

    connectable = create_engine(
        url,
        poolclass=pool.NullPool,
        connect_args=connect_args,
    )
    with connectable.connect() as connection:
        context.configure(connection=connection, target_metadata=target_metadata)
        with context.begin_transaction():
            context.run_migrations()


if context.is_offline_mode():
    run_migrations_offline()
else:
    run_migrations_online()
