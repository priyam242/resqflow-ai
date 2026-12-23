"""Shared test fixtures ensuring deterministic SQLite engine disposal without masking warnings."""

from __future__ import annotations

import gc
from pathlib import Path
import sys
import weakref

import pytest
from sqlalchemy.orm import close_all_sessions

BACKEND_DIR = Path(__file__).resolve().parents[1]
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

import app.database as app_database  # noqa: E402

_CREATED_ENGINES: weakref.WeakSet = weakref.WeakSet()
_ORIG_CREATE_DB_ENGINE = app_database.create_db_engine


def _tracked_create_db_engine(*args, **kwargs):
    engine = _ORIG_CREATE_DB_ENGINE(*args, **kwargs)
    _CREATED_ENGINES.add(engine)
    return engine


app_database.create_db_engine = _tracked_create_db_engine


@pytest.fixture(autouse=True)
def _dispose_test_sqlite_engines():
    """Dispose all engines created during a test so no SQLite connection triggers ResourceWarning."""
    yield
    close_all_sessions()
    for engine in list(_CREATED_ENGINES):
        try:
            engine.dispose()
        except Exception:
            pass
    _CREATED_ENGINES.clear()
    gc.collect()
