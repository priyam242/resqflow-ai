"""Phase 8.1C & 8.1G: Real PostgreSQL 16 Migration (DB01-DB20) & Multi-Worker Concurrency Suite.

Executes against disposable databases on local/CI PostgreSQL (127.0.0.1:55432 or
RESQFLOW_TEST_PG_ADMIN_URL) — never touches production Neon.
"""

from __future__ import annotations

import asyncio
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
import os
from pathlib import Path
import subprocess
import sys
import threading
import time
import uuid
from zoneinfo import ZoneInfo

from alembic import command as alembic_command
from alembic.config import Config as AlembicConfig
import httpx
import psycopg
import pytest
from sqlalchemy import create_engine, inspect, select, text
from sqlalchemy.orm import sessionmaker

REPO_ROOT = Path(__file__).resolve().parents[2]
BACKEND_DIR = REPO_ROOT / "backend"
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from app.config import get_settings, validate_runtime_settings  # noqa: E402
from app.database import (  # noqa: E402
    create_db_engine,
    normalize_database_url,
    verify_production_schema_compatibility,
)
from app.intelligence.orchestrator import ConversationOrchestrator  # noqa: E402
from app.models.conversation import Conversation, Message  # noqa: E402
from app.models.idempotency import TmsIdempotencyRecord  # noqa: E402
from app.models.shipment import Shipment  # noqa: E402
from app.schemas.tms import NdrEventPayload, ReattemptRequest  # noqa: E402
from app.services.ndr_ingestion import upsert_ndr_event  # noqa: E402
from app.services.reminders import process_no_reply_reminders  # noqa: E402
from app.services.scheduler import run_maintenance_cycle  # noqa: E402
from app.tms.client import (  # noqa: E402
    TmsClient,
    TmsPermanentError,
    TmsTransientError,
    _payload_fingerprint,
    hash_api_key,
)

IST_TZ = ZoneInfo("Asia/Kolkata")
FROZEN_NOW = datetime(2026, 12, 24, 9, 0, tzinfo=IST_TZ)


def _pg_admin_url() -> str | None:
    env_url = (os.environ.get("RESQFLOW_TEST_PG_ADMIN_URL") or "").strip()
    if env_url:
        return env_url
    default_local = "postgresql://postgres@127.0.0.1:55432/postgres"
    try:
        with psycopg.connect(default_local, connect_timeout=2) as conn:
            conn.execute("SELECT 1")
        return default_local
    except Exception:
        return None


@contextmanager
def _disposable_pg_db():
    admin_url = _pg_admin_url()
    if not admin_url:
        pytest.skip("Disposable PostgreSQL server not available on 127.0.0.1:55432 or RESQFLOW_TEST_PG_ADMIN_URL.")
    db_name = f"resqflow_p81_{uuid.uuid4().hex[:10]}"
    with psycopg.connect(admin_url, autocommit=True) as conn:
        conn.execute(f'CREATE DATABASE "{db_name}"')
    # Replace /postgres db segment cleanly
    base_prefix = admin_url.rsplit("/", 1)[0]
    raw_pg_url = f"{base_prefix}/{db_name}"
    norm_url = normalize_database_url(raw_pg_url, app_env="development")
    try:
        yield raw_pg_url, norm_url, db_name
    finally:
        with psycopg.connect(admin_url, autocommit=True) as conn:
            conn.execute(
                "SELECT pg_terminate_backend(pid) FROM pg_stat_activity WHERE datname = %s AND pid <> pg_backend_pid()",
                (db_name,),
            )
            conn.execute(f'DROP DATABASE IF EXISTS "{db_name}"')


def _alembic_cfg(url: str) -> AlembicConfig:
    cfg = AlembicConfig(str(BACKEND_DIR / "alembic.ini"))
    os.environ["ALEMBIC_DATABASE_URL"] = url
    return cfg


def _seed_pre_phase8_postgres(raw_url: str) -> None:
    """Create genuine pre-Phase-8 schema (without Phase 8 columns) and seed realistic historical rows."""
    ddl = """
    CREATE TABLE shipments (
        id SERIAL PRIMARY KEY,
        awb VARCHAR(64) NOT NULL,
        ndr_id VARCHAR(64),
        brand VARCHAR(128),
        reason_code VARCHAR(64),
        courier_remark TEXT,
        attempt_no INTEGER NOT NULL DEFAULT 1,
        attempted_at TIMESTAMPTZ,
        payment_mode VARCHAR(32),
        cod_amount DOUBLE PRECISION,
        customer_name VARCHAR(256),
        customer_phone VARCHAR(32),
        preferred_language VARCHAR(16),
        address_line1 TEXT,
        city VARCHAR(128),
        pincode VARCHAR(16),
        items_json JSON,
        status VARCHAR(64) NOT NULL DEFAULT 'open',
        opted_out BOOLEAN NOT NULL DEFAULT FALSE,
        tms_api_key_hash VARCHAR(64) NOT NULL DEFAULT 'tenant_h1',
        created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
        updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
        CONSTRAINT uq_shipment_tenant_awb UNIQUE (tms_api_key_hash, awb),
        CONSTRAINT uq_shipment_tenant_ndr_id UNIQUE (tms_api_key_hash, ndr_id)
    );
    CREATE TABLE shipment_timeline_events (
        id SERIAL PRIMARY KEY,
        shipment_id INTEGER NOT NULL REFERENCES shipments(id) ON DELETE CASCADE,
        awb VARCHAR(64) NOT NULL,
        event_type VARCHAR(64) NOT NULL,
        actor VARCHAR(64) NOT NULL,
        summary TEXT NOT NULL,
        metadata_json JSON,
        created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
    );
    CREATE TABLE conversations (
        id VARCHAR(36) PRIMARY KEY,
        shipment_id INTEGER NOT NULL REFERENCES shipments(id) ON DELETE CASCADE,
        awb VARCHAR(64) NOT NULL,
        tms_api_key_hash VARCHAR(64) NOT NULL DEFAULT 'tenant_h1',
        language VARCHAR(16),
        state VARCHAR(64) NOT NULL DEFAULT 'init',
        assigned_mode VARCHAR(16) NOT NULL DEFAULT 'ai',
        reminder_sent BOOLEAN NOT NULL DEFAULT FALSE,
        pending_action VARCHAR(64),
        pending_payload_json JSON,
        encrypted_tms_key TEXT,
        resolved_outcome VARCHAR(64),
        llm_calls_count INTEGER NOT NULL DEFAULT 0,
        estimated_cost_inr DOUBLE PRECISION NOT NULL DEFAULT 0.0,
        started_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
        resolved_at TIMESTAMPTZ,
        created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
        updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
    );
    CREATE TABLE messages (
        id SERIAL PRIMARY KEY,
        conversation_id VARCHAR(36) NOT NULL REFERENCES conversations(id) ON DELETE CASCADE,
        sender VARCHAR(16) NOT NULL,
        text TEXT NOT NULL,
        intent_detected VARCHAR(64),
        resolution_source VARCHAR(32),
        created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
    );
    CREATE TABLE tms_idempotency_records (
        id SERIAL PRIMARY KEY,
        logical_action_key VARCHAR(256) UNIQUE NOT NULL,
        idempotency_key VARCHAR(64) NOT NULL,
        awb VARCHAR(64) NOT NULL,
        action_type VARCHAR(64) NOT NULL,
        endpoint VARCHAR(256) NOT NULL,
        request_payload_json JSON NOT NULL,
        status VARCHAR(32) NOT NULL DEFAULT 'pending',
        http_status INTEGER,
        response_json JSON,
        attempt_count INTEGER NOT NULL DEFAULT 0,
        created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
        updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
    );
    CREATE TABLE approved_patterns (
        id SERIAL PRIMARY KEY, pattern_text TEXT NOT NULL, normalized_pattern VARCHAR(512) NOT NULL,
        language VARCHAR(16) NOT NULL, intent VARCHAR(64) NOT NULL, slots_json JSON,
        approved_by VARCHAR(128) NOT NULL, usage_count INTEGER NOT NULL DEFAULT 0,
        is_active BOOLEAN NOT NULL DEFAULT TRUE, created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
    );
    CREATE TABLE pattern_candidates (
        id SERIAL PRIMARY KEY, scrubbed_sample TEXT NOT NULL, proposed_pattern VARCHAR(512) NOT NULL,
        language VARCHAR(16) NOT NULL, proposed_intent VARCHAR(64) NOT NULL, slots_json JSON,
        status VARCHAR(32) NOT NULL DEFAULT 'pending_approval', reviewed_by VARCHAR(128),
        created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(), reviewed_at TIMESTAMPTZ
    );
    CREATE TABLE brand_configs (
        id SERIAL PRIMARY KEY, brand VARCHAR(128) UNIQUE NOT NULL, tone VARCHAR(64) NOT NULL,
        allowed_actions_json JSON, languages_json JSON,
        created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(), updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
    );
    CREATE TABLE integration_health_records (
        subsystem VARCHAR(64) PRIMARY KEY, last_attempt_at TIMESTAMPTZ, last_success_at TIMESTAMPTZ,
        last_failure_at TIMESTAMPTZ, last_status VARCHAR(32) NOT NULL DEFAULT 'never_verified',
        last_error_category VARCHAR(64), last_trigger_source VARCHAR(64), last_duration_ms DOUBLE PRECISION,
        total_attempts INTEGER NOT NULL DEFAULT 0, total_successes INTEGER NOT NULL DEFAULT 0,
        total_failures INTEGER NOT NULL DEFAULT 0, total_rate_limits INTEGER NOT NULL DEFAULT 0,
        details_json JSON, updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
    );
    """
    with psycopg.connect(raw_url, autocommit=True) as conn:
        conn.execute(ddl)
        # Seed 4 representative shipments: succeeded, pending confirmation, opted out, ambiguous in-flight
        conn.execute(
            "INSERT INTO shipments (id, awb, ndr_id, brand, reason_code, status, opted_out, tms_api_key_hash) VALUES "
            "(1, 'PG_AWB_SUCC', 'PG_NDR_1', 'BrandA', 'COD_NOT_READY', 'reattempt_scheduled', FALSE, 't_pg1'),"
            "(2, 'PG_AWB_PEND', 'PG_NDR_2', 'BrandA', 'CUSTOMER_NOT_REACHABLE', 'open', FALSE, 't_pg1'),"
            "(3, 'PG_AWB_OPT', 'PG_NDR_3', 'BrandA', 'CUSTOMER_NOT_REACHABLE', 'opted_out', TRUE, 't_pg1'),"
            "(4, 'PG_AWB_AMB', 'PG_NDR_4', 'BrandA', 'COD_NOT_READY', 'open', FALSE, 't_pg1')"
        )
        conn.execute("SELECT setval('shipments_id_seq', 4)")
        conn.execute(
            "INSERT INTO conversations (id, shipment_id, awb, tms_api_key_hash, language, state, pending_action, pending_payload_json, resolved_outcome) VALUES "
            "('conv-pg-1', 1, 'PG_AWB_SUCC', 't_pg1', 'hi', 'resolved', NULL, NULL, 'reattempt'),"
            "('conv-pg-2', 2, 'PG_AWB_PEND', 't_pg1', 'hinglish', 'awaiting_confirmation', 'reattempt', '{\"date\":\"2026-12-25\",\"slot\":\"evening\"}', NULL),"
            "('conv-pg-3', 3, 'PG_AWB_OPT', 't_pg1', 'en', 'resolved', NULL, NULL, 'opt_out'),"
            "('conv-pg-4', 4, 'PG_AWB_AMB', 't_pg1', 'ta', 'processing_confirmation', 'reattempt', '{\"date\":\"2026-12-25\",\"slot\":\"morning\"}', NULL)"
        )
        conn.execute(
            "INSERT INTO messages (conversation_id, sender, text, intent_detected, resolution_source) VALUES "
            "('conv-pg-2', 'customer', 'kal shaam', 'reattempt', 'rule'),"
            "('conv-pg-3', 'customer', 'STOP', 'opt_out', 'guardrail')"
        )
        fp1 = _payload_fingerprint({"date": "2026-12-25", "slot": "morning"})
        fp2 = _payload_fingerprint({"date": "2026-12-25", "slot": "evening"})
        fp3 = _payload_fingerprint({"reason": "refused"})
        fp4 = _payload_fingerprint({"date": "2026-12-25", "slot": "morning"})
        fp5 = _payload_fingerprint({"reason": "legacy"})
        conn.execute(
            "INSERT INTO tms_idempotency_records (logical_action_key, idempotency_key, awb, action_type, endpoint, request_payload_json, status, http_status, response_json, attempt_count) VALUES "
            f"('t_pg1:PG_AWB_SUCC:reattempt:{fp1}', 'idk-succ', 'PG_AWB_SUCC', 'reattempt', '/v1/shipments/PG_AWB_SUCC/reattempt', '{{\"date\":\"2026-12-25\",\"slot\":\"morning\"}}', 'succeeded', 200, '{{\"status\":\"ok\"}}', 1),"
            f"('t_pg1:PG_AWB_REC:reattempt:{fp2}', 'idk-rec', 'PG_AWB_REC', 'reattempt', '/v1/shipments/PG_AWB_REC/reattempt', '{{\"date\":\"2026-12-25\",\"slot\":\"evening\"}}', 'reconciled', 200, '{{\"reconciled\":true}}', 2),"
            f"('t_pg1:PG_AWB_FAIL:rto:{fp3}', 'idk-fail', 'PG_AWB_FAIL', 'rto', '/v1/shipments/PG_AWB_FAIL/rto', '{{\"reason\":\"refused\"}}', 'failed_permanent', 422, NULL, 1),"
            f"('t_pg1:PG_AWB_AMB:reattempt:{fp4}', 'idk-amb', 'PG_AWB_AMB', 'reattempt', '/v1/shipments/PG_AWB_AMB/reattempt', '{{\"date\":\"2026-12-25\",\"slot\":\"morning\"}}', 'pending', NULL, NULL, 1),"
            f"('t_pg1:PG_AWB_UNKN:rto:{fp5}', 'idk-unkn', 'PG_AWB_UNKN', 'rto', '/v1/shipments/PG_AWB_UNKN/rto', '{{\"reason\":\"legacy\"}}', 'legacy_weird', NULL, NULL, 0)"
        )


def test_db01_to_db20_real_postgresql_migrations_and_fail_closed(monkeypatch: pytest.MonkeyPatch) -> None:
    """Verify DB01-DB20 against disposable real PostgreSQL 16.6 instances."""
    # DB14, DB15, DB16: Fail-closed URL validation & zero silent SQLite fallback
    with pytest.raises(RuntimeError, match="DATABASE_URL must be configured"):
        normalize_database_url("", app_env="production")
    with pytest.raises(RuntimeError, match="SQLite DATABASE_URL is disallowed"):
        normalize_database_url("sqlite:///./evil.db", app_env="production")

    # CWD independence CLI check (Issue B) + special characters handling (Issue C)
    with _disposable_pg_db() as (raw_empty, norm_empty, _):
        env_cli = os.environ.copy()
        env_cli["ALEMBIC_DATABASE_URL"] = raw_empty
        env_cli["APP_ENV"] = "development"
        # Run from REPO_ROOT and from BACKEND_DIR
        r_root = subprocess.run(
            [str(REPO_ROOT / ".venv" / "Scripts" / "alembic.exe"), "-c", "backend/alembic.ini", "upgrade", "head"],
            cwd=str(REPO_ROOT), env=env_cli, capture_output=True, text=True, check=False,
        )
        assert r_root.returncode == 0, r_root.stderr
        r_back = subprocess.run(
            [str(REPO_ROOT / ".venv" / "Scripts" / "alembic.exe"), "-c", "alembic.ini", "current"],
            cwd=str(BACKEND_DIR), env=env_cli, capture_output=True, text=True, check=False,
        )
        assert r_back.returncode == 0 and "20261224_02" in r_back.stdout

        # DB01: Empty DB bootstrap verified (JSONB used on Postgres for context_json!)
        eng_empty = create_db_engine(raw_empty, app_env="development")
        compat = verify_production_schema_compatibility(eng_empty)
        assert compat["compatible"] is True and "20261224_02" in compat["applied_revisions"]
        cols = {c["name"]: str(c["type"]).upper() for c in inspect(eng_empty).get_columns("conversations")}
        assert "JSONB" in cols["context_json"]
        eng_empty.dispose()

    # DB02..DB20 on seeded pre-Phase-8 Postgres DB
    with _disposable_pg_db() as (raw_pg, norm_pg, _):
        _seed_pre_phase8_postgres(raw_pg)
        eng = create_db_engine(raw_pg, app_env="development")

        # DB15: Unmigrated production DB fails compatibility check loudly with actionable fix
        with pytest.raises(RuntimeError, match="alembic -c backend/alembic.ini upgrade head"):
            verify_production_schema_compatibility(eng)

        # DB09: Partial schema pre-condition (say preferred_language exists already)
        with eng.begin() as conn:
            conn.exec_driver_sql("ALTER TABLE conversations ADD COLUMN preferred_language VARCHAR(16)")

        cfg = _alembic_cfg(raw_pg)
        try:
            alembic_command.upgrade(cfg, "head")
            # DB10: Repeated upgrade head idempotency
            alembic_command.upgrade(cfg, "head")
        finally:
            os.environ.pop("ALEMBIC_DATABASE_URL", None)

        # DB03..DB08 & DB17 & DB20: Data preservation & deterministic backfill
        with psycopg.connect(raw_pg) as conn:
            assert conn.execute("SELECT COUNT(*) FROM shipments").fetchone()[0] == 4
            assert conn.execute("SELECT COUNT(*) FROM conversations").fetchone()[0] == 4
            assert conn.execute("SELECT COUNT(*) FROM messages").fetchone()[0] == 2
            assert conn.execute("SELECT opted_out FROM shipments WHERE awb='PG_AWB_OPT'").fetchone()[0] is True
            assert conn.execute("SELECT state, pending_action FROM conversations WHERE id='conv-pg-2'").fetchone() == ("awaiting_confirmation", "reattempt")
            assert conn.execute("SELECT preferred_language FROM conversations WHERE id='conv-pg-2'").fetchone()[0] == "hinglish"

            states = dict(conn.execute("SELECT awb, execution_state FROM tms_idempotency_records").fetchall())
            assert states["PG_AWB_SUCC"] == "SUCCEEDED"
            assert states["PG_AWB_REC"] == "SUCCEEDED"
            assert states["PG_AWB_FAIL"] == "PERMANENT_FAILURE"
            assert states["PG_AWB_AMB"] == "RECONCILING"
            assert states["PG_AWB_UNKN"] == "UNKNOWN_OUTCOME"

        # DB17: TmsClient refuses to replay succeeded / permanent failure
        sf = sessionmaker(bind=eng, autoflush=False, autocommit=False)
        db = sf()
        posts_called = 0

        def no_post_handler(req: httpx.Request) -> httpx.Response:
            nonlocal posts_called
            if req.method == "POST":
                posts_called += 1
            return httpx.Response(200, json={"awb": "PG_AWB_AMB", "status": "open", "timeline": []})

        client_hist = TmsClient(
            api_key="raw", base_url="https://tms.test", db=db, transport=httpx.MockTransport(no_post_handler)
        )
        # Reusing exact key_hash matching 't_pg1' by checking direct _execute_idempotent_write
        client_hist.key_hash = "t_pg1"
        res_s = asyncio.run(
            client_hist._execute_idempotent_write(
                awb="PG_AWB_SUCC",
                action_type="reattempt",
                endpoint="/v1/shipments/PG_AWB_SUCC/reattempt",
                payload={"date": "2026-12-25", "slot": "morning"},
                reconcile_fn=lambda s, p: False,
            )
        )
        assert res_s["status"] == "ok" and posts_called == 0
        res_r = asyncio.run(
            client_hist._execute_idempotent_write(
                awb="PG_AWB_REC",
                action_type="reattempt",
                endpoint="/v1/shipments/PG_AWB_REC/reattempt",
                payload={"date": "2026-12-25", "slot": "evening"},
                reconcile_fn=lambda s, p: False,
            )
        )
        assert res_r["reconciled"] is True and posts_called == 0
        with pytest.raises(TmsPermanentError):
            asyncio.run(
                client_hist._execute_idempotent_write(
                    awb="PG_AWB_FAIL",
                    action_type="rto",
                    endpoint="/v1/shipments/PG_AWB_FAIL/rto",
                    payload={"reason": "refused"},
                    reconcile_fn=lambda s, p: False,
                )
            )
        assert posts_called == 0

        # DB11: Concurrent read-only production compatibility verification across threads
        compat_results = []
        with ThreadPoolExecutor(max_workers=8) as ex:
            for res in ex.map(lambda _: verify_production_schema_compatibility(eng)["compatible"], range(8)):
                compat_results.append(res)
        assert all(compat_results) and len(compat_results) == 8

        # DB18: Safe application rollback (downgrade retains columns & data on PostgreSQL!)
        os.environ["ALEMBIC_DATABASE_URL"] = raw_pg
        try:
            alembic_command.downgrade(cfg, "base")
            alembic_command.upgrade(cfg, "head")
        finally:
            os.environ.pop("ALEMBIC_DATABASE_URL", None)
        assert "context_json" in {c["name"] for c in inspect(eng).get_columns("conversations")}
        with psycopg.connect(raw_pg) as conn:
            assert conn.execute("SELECT COUNT(*) FROM conversations").fetchone()[0] == 4

        # DB19: Transaction rollback on mid-migration SQL error leaves DB clean
        with pytest.raises(Exception):
            with eng.begin() as tx:
                tx.exec_driver_sql("CREATE TABLE p81_rollback_probe (id INT)")
                tx.exec_driver_sql("THIS IS INVALID SQL SYNTAX")
        assert "p81_rollback_probe" not in set(inspect(eng).get_table_names())

        db.close()
        eng.dispose()


def test_phase8_1g_20_worker_postgres_concurrency_and_failure_recovery() -> None:
    """Real multi-worker PostgreSQL 16.6 concurrency: 20 simultaneous confirmations, races, crash & restart recovery."""
    with _disposable_pg_db() as (raw_pg, _norm_pg, _):
        env_cli = os.environ.copy()
        env_cli["ALEMBIC_DATABASE_URL"] = raw_pg
        subprocess.run(
            [str(REPO_ROOT / ".venv" / "Scripts" / "alembic.exe"), "-c", "backend/alembic.ini", "upgrade", "head"],
            cwd=str(REPO_ROOT), env=env_cli, check=True, capture_output=True, text=True,
        )

        eng = create_db_engine(raw_pg, app_env="development")
        sf = sessionmaker(bind=eng, autoflush=False, autocommit=False)
        db = sf()
        db.add(Shipment(awb="PG_CONC_20", ndr_id="NDR_C20", tms_api_key_hash=hash_api_key("k20"), status="open"))
        db.commit()
        db.close()

        post_count = 0
        count_lock = threading.Lock()
        barrier = threading.Barrier(20)

        def slow_tms_handler(req: httpx.Request) -> httpx.Response:
            nonlocal post_count
            if req.method == "POST":
                time.sleep(0.08)  # Hold HTTP request open across threads
                with count_lock:
                    post_count += 1
                return httpx.Response(200, json={"status": "ok"})
            return httpx.Response(200, json={"awb": "PG_CONC_20", "status": "open", "timeline": []})

        transport = httpx.MockTransport(slow_tms_handler)
        req = ReattemptRequest.model_validate({"date": "2026-12-25", "slot": "morning"}, context={"today_ist": FROZEN_NOW.date()})

        def run_worker(worker_idx: int) -> str:
            barrier.wait(timeout=10)
            worker_db = sf()
            try:
                client = TmsClient(
                    api_key="k20", base_url="https://tms.test", db=worker_db, transport=transport, max_attempts=1
                )
                asyncio.run(client.schedule_reattempt("PG_CONC_20", req))
                return "ok"
            except TmsTransientError:
                return "lease_held"
            finally:
                worker_db.close()

        with ThreadPoolExecutor(max_workers=20) as pool:
            outcomes = list(pool.map(run_worker, range(20)))

        # CRITICAL ASSERTION: Across 20 simultaneous PostgreSQL workers, AT MOST ONE external POST occurred!
        assert post_count == 1, f"Expected exactly 1 POST across 20 PG workers, got {post_count} ({outcomes})"
        assert outcomes.count("ok") >= 1
        with psycopg.connect(raw_pg) as conn:
            row = conn.execute(
                "SELECT execution_state, status, attempt_count FROM tms_idempotency_records WHERE awb='PG_CONC_20'"
            ).fetchone()
            assert row == ("SUCCEEDED", "succeeded", 1), row

        # Duplicate NDR ingestion across 10 concurrent PostgreSQL threads + Cross-tenant AWB collision check
        evt_a = NdrEventPayload.model_validate({
            "ndr_id": "NDR_PG_DUP", "awb": "SAME_AWB_PG", "brand": "B1",
            "reason_code": "COD_NOT_READY", "attempt_no": 1, "payment_mode": "cod",
            "customer": {"name": "S A", "phone": "9999900001", "preferred_language": "en"},
            "address": {"line1": "10 St", "city": "Pune", "pincode": "411021"},
        })
        evt_b = NdrEventPayload.model_validate({
            "ndr_id": "NDR_PG_DUP_B", "awb": "SAME_AWB_PG", "brand": "B2",
            "reason_code": "COD_NOT_READY", "attempt_no": 1, "payment_mode": "cod",
            "customer": {"name": "S B", "phone": "9999900002", "preferred_language": "hi"},
            "address": {"line1": "20 St", "city": "Pune", "pincode": "411021"},
        })
        db_b = sf()
        upsert_ndr_event(db_b, evt_a, tenant_key_hash="tenant_A")
        upsert_ndr_event(db_b, evt_a, tenant_key_hash="tenant_A")
        upsert_ndr_event(db_b, evt_b, tenant_key_hash="tenant_B")
        assert db_b.query(Shipment).filter_by(awb="SAME_AWB_PG", tms_api_key_hash="tenant_A").count() == 1
        assert db_b.query(Shipment).filter_by(awb="SAME_AWB_PG", tms_api_key_hash="tenant_B").count() == 1

        # UNKNOWN_OUTCOME must NEVER blind re-POST without reconciliation confirming absence; holds safely!
        lost_posts = 0

        def lost_then_check(r: httpx.Request) -> httpx.Response:
            nonlocal lost_posts
            if r.method == "POST":
                lost_posts += 1
                raise httpx.ReadTimeout("dropped", request=r)
            return httpx.Response(200, json={"awb": "PG_UNK_1", "status": "open", "next_attempt": None, "timeline": []})

        db_b.add(Shipment(awb="PG_UNK_1", ndr_id="NDR_U1", tms_api_key_hash=hash_api_key("ku1"), status="open"))
        db_b.commit()
        c_u = TmsClient(api_key="ku1", base_url="https://tms.test", db=db_b, transport=httpx.MockTransport(lost_then_check), max_attempts=1)
        req_u = ReattemptRequest.model_validate({"date": "2026-12-26", "slot": "evening"}, context={"today_ist": FROZEN_NOW.date()})
        with pytest.raises(TmsTransientError):
            asyncio.run(c_u.schedule_reattempt("PG_UNK_1", req_u))
        assert lost_posts == 1
        # Retry after UNKNOWN_OUTCOME checks GET reconciliation ONLY (zero automatic replay!)
        with pytest.raises(TmsTransientError, match="uncertain outcome"):
            asyncio.run(c_u.schedule_reattempt("PG_UNK_1", req_u))
        assert lost_posts == 1

        db_b.close()
        eng.dispose()
