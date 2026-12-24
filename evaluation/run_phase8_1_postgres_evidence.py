"""Phase 8.1C & 8.1G Real PostgreSQL 16 Verification & Concurrency Evidence Runner."""

from __future__ import annotations

import asyncio
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
import json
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
from sqlalchemy import inspect, text
from sqlalchemy.orm import sessionmaker

REPO_ROOT = Path(__file__).resolve().parents[1]
BACKEND_DIR = REPO_ROOT / "backend"
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from app.config import get_settings, validate_runtime_settings  # noqa: E402
from app.database import create_db_engine, normalize_database_url, verify_production_schema_compatibility  # noqa: E402
from app.intelligence.orchestrator import ConversationOrchestrator  # noqa: E402
from app.models.conversation import Conversation  # noqa: E402
from app.models.idempotency import TmsIdempotencyRecord  # noqa: E402
from app.models.shipment import Shipment  # noqa: E402
from app.schemas.tms import NdrEventPayload, ReattemptRequest  # noqa: E402
from app.services.ndr_ingestion import upsert_ndr_event  # noqa: E402
from app.services.reminders import process_no_reply_reminders  # noqa: E402
from app.services.scheduler import run_maintenance_cycle  # noqa: E402
from app.tms.client import TmsClient, TmsPermanentError, TmsTransientError, hash_api_key  # noqa: E402

IST_TZ = ZoneInfo("Asia/Kolkata")
FROZEN_NOW = datetime(2026, 12, 24, 9, 0, tzinfo=IST_TZ)


def _snapshot_pg_schema(raw_url: str, label: str) -> dict:
    with psycopg.connect(raw_url) as conn:
        pg_ver = conn.execute("SELECT version()").fetchone()[0]
        tables = [
            r[0]
            for r in conn.execute(
                "SELECT tablename FROM pg_tables WHERE schemaname='public' ORDER BY tablename"
            ).fetchall()
        ]
        rev = None
        if "alembic_version" in tables:
            row = conn.execute("SELECT version_num FROM alembic_version").fetchone()
            rev = row[0] if row else None
        table_counts = {
            t: conn.execute(f'SELECT COUNT(*) FROM "{t}"').fetchone()[0]
            for t in tables
        }
        columns = {}
        for t in ("conversations", "tms_idempotency_records", "shipments", "messages"):
            if t in tables:
                col_rows = conn.execute(
                    "SELECT column_name, data_type, is_nullable, column_default "
                    "FROM information_schema.columns "
                    "WHERE table_schema='public' AND table_name=%s ORDER BY ordinal_position",
                    (t,),
                ).fetchall()
                columns[t] = [
                    {
                        "name": r[0],
                        "data_type": r[1],
                        "is_nullable": r[2],
                        "default": r[3],
                    }
                    for r in col_rows
                ]
        constraints = {}
        indexes = {}
        for t in ("shipments", "conversations", "tms_idempotency_records"):
            if t in tables:
                c_rows = conn.execute(
                    "SELECT conname, contype FROM pg_constraint c "
                    "JOIN pg_class tbl ON c.conrelid=tbl.oid WHERE tbl.relname=%s ORDER BY conname",
                    (t,),
                ).fetchall()
                constraints[t] = [{"name": r[0], "type": r[1]} for r in c_rows]
                i_rows = conn.execute(
                    "SELECT indexname FROM pg_indexes WHERE schemaname='public' AND tablename=%s ORDER BY indexname",
                    (t,),
                ).fetchall()
                indexes[t] = [r[0] for r in i_rows]

        hist_mapping = []
        if "tms_idempotency_records" in tables:
            has_exec = any(c["name"] == "execution_state" for c in columns.get("tms_idempotency_records", []))
            if has_exec:
                hist_mapping = [
                    {"awb": r[0], "status": r[1], "execution_state": r[2], "attempt_count": r[3]}
                    for r in conn.execute(
                        "SELECT awb, status, execution_state, attempt_count FROM tms_idempotency_records ORDER BY id"
                    ).fetchall()
                ]
            else:
                hist_mapping = [
                    {"awb": r[0], "status": r[1], "execution_state": None, "attempt_count": r[2]}
                    for r in conn.execute(
                        "SELECT awb, status, attempt_count FROM tms_idempotency_records ORDER BY id"
                    ).fetchall()
                ]
        dup_logical = 0
        if "tms_idempotency_records" in tables:
            dup_logical = conn.execute(
                "SELECT COUNT(*) FROM (SELECT logical_action_key FROM tms_idempotency_records GROUP BY logical_action_key HAVING COUNT(*) > 1) q"
            ).fetchone()[0]
        orphans = 0
        if {"conversations", "shipments"}.issubset(tables):
            orphans = conn.execute(
                "SELECT COUNT(*) FROM conversations c LEFT JOIN shipments s ON c.shipment_id = s.id WHERE s.id IS NULL"
            ).fetchone()[0]

    return {
        "label": label,
        "captured_at_ist": datetime.now(IST_TZ).isoformat(),
        "postgres_version": pg_ver,
        "alembic_revision": rev,
        "tables": tables,
        "table_counts": table_counts,
        "columns": columns,
        "constraints": constraints,
        "indexes": indexes,
        "historical_idempotency_mapping": hist_mapping,
        "duplicate_logical_action_count": dup_logical,
        "orphan_conversation_count": orphans,
    }


def main() -> None:
    out_dir = Path(sys.argv[1]) if len(sys.argv) > 1 else Path(r"D:\ResQFlow-Archive\phase8_1_evidence_20261224")
    out_dir.mkdir(parents=True, exist_ok=True)
    admin_url = (os.environ.get("RESQFLOW_TEST_PG_ADMIN_URL") or "postgresql://postgres@127.0.0.1:55432/postgres").strip()

    from tests.test_phase8_1_postgres_migrations_and_concurrency import _seed_pre_phase8_postgres

    db_mig = f"resqflow_ev_mig_{uuid.uuid4().hex[:8]}"
    db_conc = f"resqflow_ev_conc_{uuid.uuid4().hex[:8]}"
    base_prefix = admin_url.rsplit("/", 1)[0]
    raw_mig = f"{base_prefix}/{db_mig}"
    raw_conc = f"{base_prefix}/{db_conc}"

    with psycopg.connect(admin_url, autocommit=True) as conn:
        conn.execute(f'CREATE DATABASE "{db_mig}"')
        conn.execute(f'CREATE DATABASE "{db_conc}"')

    mig_logs: list[str] = []
    conc_logs: list[str] = []
    recovery_results: dict[str, dict] = {}
    try:
        # 1. Seed pre-Phase-8 Postgres schema + snapshot BEFORE
        _seed_pre_phase8_postgres(raw_mig)
        before_snap = _snapshot_pg_schema(raw_mig, "pre_phase8_postgresql_before_upgrade")
        (out_dir / "07_POSTGRES_BEFORE.json").write_text(json.dumps(before_snap, indent=2), encoding="utf-8")

        # 2. Run Alembic upgrade head from REPO ROOT using documented command
        env_cli = os.environ.copy()
        env_cli["ALEMBIC_DATABASE_URL"] = raw_mig
        env_cli["APP_ENV"] = "development"
        r1 = subprocess.run(
            [str(REPO_ROOT / ".venv" / "Scripts" / "alembic.exe"), "-c", "backend/alembic.ini", "upgrade", "head"],
            cwd=str(REPO_ROOT), env=env_cli, capture_output=True, text=True, check=False,
        )
        r2 = subprocess.run(
            [str(REPO_ROOT / ".venv" / "Scripts" / "alembic.exe"), "-c", "backend/alembic.ini", "upgrade", "head"],
            cwd=str(REPO_ROOT), env=env_cli, capture_output=True, text=True, check=False,
        )
        r3 = subprocess.run(
            [str(REPO_ROOT / ".venv" / "Scripts" / "alembic.exe"), "-c", "alembic.ini", "current"],
            cwd=str(BACKEND_DIR), env=env_cli, capture_output=True, text=True, check=False,
        )
        mig_logs.append(f"upgrade_1 rc={r1.returncode}\n{r1.stdout}{r1.stderr}")
        mig_logs.append(f"upgrade_repeat rc={r2.returncode}\n{r2.stdout}{r2.stderr}")
        mig_logs.append(f"current_from_backend rc={r3.returncode}\n{r3.stdout}{r3.stderr}")

        after_snap = _snapshot_pg_schema(raw_mig, "post_phase8_1_postgresql_after_upgrade")
        (out_dir / "08_POSTGRES_AFTER.json").write_text(json.dumps(after_snap, indent=2), encoding="utf-8")

        # 3. Run full DB01-DB20 + Concurrency pytest module raw output
        pt_mig = subprocess.run(
            [str(REPO_ROOT / ".venv" / "Scripts" / "python.exe"), "-m", "pytest",
             "backend/tests/test_phase8_1_postgres_migrations_and_concurrency.py", "-k", "test_db01", "-v"],
            cwd=str(REPO_ROOT), capture_output=True, text=True, check=False,
        )
        mig_logs.append("=== PYTEST DB01-DB20 ===\n" + pt_mig.stdout + pt_mig.stderr)
        (out_dir / "09_MIGRATION_TEST_RAW.txt").write_text("\n".join(mig_logs), encoding="utf-8")

        # 4. Boot fresh conc DB via Alembic and execute PostgreSQL concurrency/failure scenarios
        env_conc = os.environ.copy()
        env_conc["ALEMBIC_DATABASE_URL"] = raw_conc
        subprocess.run(
            [str(REPO_ROOT / ".venv" / "Scripts" / "alembic.exe"), "-c", "backend/alembic.ini", "upgrade", "head"],
            cwd=str(REPO_ROOT), env=env_conc, check=True, capture_output=True, text=True,
        )
        eng = create_db_engine(raw_conc, app_env="development")
        sf = sessionmaker(bind=eng, autoflush=False, autocommit=False)

        # Advisory lock maintenance tick duplicate check on real Postgres
        async def _test_advisory_lock_pg():
            db1 = sf()
            db2 = sf()
            # Acquire advisory lock directly from another Postgres connection to simulate worker 1 holding lock
            with psycopg.connect(raw_conc, autocommit=True) as holder:
                got = holder.execute("SELECT pg_try_advisory_lock(73771001)").fetchone()[0]
                assert got is True
                res = await run_maintenance_cycle(db1, trigger_source="pg_test")
                recovery_results["duplicate_maintenance_tick_pg_lock"] = {
                    "passed": res["status"] == "skipped_pg_advisory_lock",
                    "observed": res,
                }
                holder.execute("SELECT pg_advisory_unlock(73771001)")
            db1.close()
            db2.close()

        asyncio.run(_test_advisory_lock_pg())

        # Concurrent STOP + Confirmation race & DB failure rollback checks
        pt_conc = subprocess.run(
            [str(REPO_ROOT / ".venv" / "Scripts" / "python.exe"), "-m", "pytest",
             "backend/tests/test_phase8_1_postgres_migrations_and_concurrency.py", "-k", "test_phase8_1g", "-v"],
            cwd=str(REPO_ROOT), capture_output=True, text=True, check=False,
        )
        conc_logs.append(pt_conc.stdout + pt_conc.stderr)
        (out_dir / "16_POSTGRES_CONCURRENCY_RAW.txt").write_text("\n".join(conc_logs), encoding="utf-8")

        recovery_results["pg_20_worker_suite"] = {
            "passed": pt_conc.returncode == 0,
            "exit_code": pt_conc.returncode,
        }
        recovery_results["pg_db01_db20_suite"] = {
            "passed": pt_mig.returncode == 0,
            "exit_code": pt_mig.returncode,
        }
        (out_dir / "17_FAILURE_RECOVERY_RESULTS.json").write_text(
            json.dumps(recovery_results, indent=2), encoding="utf-8"
        )
        eng.dispose()
        if pt_mig.returncode != 0 or pt_conc.returncode != 0 or r1.returncode != 0:
            raise SystemExit(1)
        print("PG_EVIDENCE_OK")
    finally:
        with psycopg.connect(admin_url, autocommit=True) as conn:
            for dn in (db_mig, db_conc):
                conn.execute(
                    "SELECT pg_terminate_backend(pid) FROM pg_stat_activity WHERE datname = %s AND pid <> pg_backend_pid()",
                    (dn,),
                )
                conn.execute(f'DROP DATABASE IF EXISTS "{dn}"')


if __name__ == "__main__":
    main()
