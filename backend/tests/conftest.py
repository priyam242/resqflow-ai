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

import app.config as app_config  # noqa: E402
import app.database as app_database  # noqa: E402

_CREATED_ENGINES: weakref.WeakSet = weakref.WeakSet()
_ORIG_CREATE_DB_ENGINE = app_database.create_db_engine
_ORIG_SETTINGS_INIT = app_config.Settings.__init__


def _tracked_create_db_engine(*args, **kwargs):
    engine = _ORIG_CREATE_DB_ENGINE(*args, **kwargs)
    _CREATED_ENGINES.add(engine)
    return engine


app_database.create_db_engine = _tracked_create_db_engine


@pytest.fixture(autouse=True)
def _isolate_tests_from_local_dotenv(monkeypatch):
    """Prevent developer root .env secrets from leaking into isolated unit tests."""

    def _clean_init(self, *args, **kwargs):
        if "_env_file" not in kwargs:
            kwargs["_env_file"] = None
        return _ORIG_SETTINGS_INIT(self, *args, **kwargs)

    monkeypatch.setattr(app_config.Settings, "__init__", _clean_init)
    app_config.get_settings.cache_clear()
    yield
    app_config.get_settings.cache_clear()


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
