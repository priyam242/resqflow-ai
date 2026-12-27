"""Safe configurable background maintenance for NDR polling, reminders, and pending STOP retries."""

from __future__ import annotations

import asyncio
from datetime import datetime, timedelta, timezone
import time
from typing import Any

from sqlalchemy import select, text
from sqlalchemy.orm import Session

from ..config import get_settings
from ..database import get_session_factory
from ..models.conversation import Conversation
from ..models.telemetry import IntegrationHealthRecord
from ..models.shipment import Shipment, ShipmentTimelineEvent, utc_now
from ..safety.crypto import decrypt_secret
from ..safety.pii import get_safe_logger
from ..tms.client import TmsClient, TmsClientError, hash_api_key
from .ndr_ingestion import poll_and_reconcile_ndrs
from .reminders import process_no_reply_reminders
from .telemetry import record_integration_event

logger = get_safe_logger(__name__)

_MAINTENANCE_LOCK = asyncio.Lock()
_PG_ADVISORY_LOCK_ID = 73771001


def _is_transaction_pooler_url(url_str: str) -> bool:
    """Detect PgBouncer / Neon transaction-pooling URLs where session advisory locks are unsafe."""
    lowered = url_str.lower()
    return (
        "-pooler." in lowered
        or ".pooler." in lowered
        or "pooler." in lowered
        or ":6543" in lowered
        or "pgbouncer=true" in lowered
    )


def _resolve_tenant_tms_key(
    db: Session,
    shipment: Shipment,
    *,
    configured_key: str = "",
) -> str | None:
    """Resolve the exact TMS API key belonging to shipment.tms_api_key_hash.

    Never returns another tenant's key or a mismatched default key.
    """
    expected_hash = (shipment.tms_api_key_hash or "").strip()
    if not expected_hash:
        return None

    if configured_key and hash_api_key(configured_key) == expected_hash:
        return configured_key

    convs = db.scalars(
        select(Conversation).where(
            Conversation.shipment_id == shipment.id,
            Conversation.tms_api_key_hash == expected_hash,
            Conversation.encrypted_tms_key.is_not(None),
        )
    ).all()
    for conv in convs:
        if not conv.encrypted_tms_key:
            continue
        try:
            candidate = decrypt_secret(conv.encrypted_tms_key)
        except ValueError:
            continue
        if candidate and hash_api_key(candidate) == expected_hash:
            return candidate

    return None


async def retry_pending_opt_outs(
    db: Session,
    tms_client: TmsClient | None = None,
    *,
    base_url: str | None = None,
    transport: Any = None,
) -> dict[str, int]:
    """Retry TMS /opt-out sync for shipments where local STOP succeeded during TMS outage.

    When tms_client is provided, only shipments matching tms_client.key_hash are retried.
    When tms_client is None, each pending shipment resolves its own tenant-scoped key
    (verified by SHA-256 hash match); shipments without a valid matching key are skipped
    and counted in skipped_missing_key.
    """
    stmt = select(Shipment).where(
        Shipment.opted_out.is_(True),
        Shipment.status == "opted_out_sync_pending",
    )
    if tms_client is not None:
        stmt = stmt.where(Shipment.tms_api_key_hash == tms_client.key_hash)

    pending = db.scalars(stmt).all()
    settings = get_settings()
    resolved_base = (base_url if base_url is not None else settings.TMS_BASE_URL).strip()
    configured_key = settings.TMS_API_KEY.strip()

    attempted = 0
    synced = 0
    failed = 0
    skipped_missing_key = 0
    clients_by_hash: dict[str, TmsClient] = {}
    if tms_client is not None:
        clients_by_hash[tms_client.key_hash] = tms_client

    for shipment in pending:
        client = clients_by_hash.get(shipment.tms_api_key_hash)
        if client is None:
            if tms_client is not None:
                skipped_missing_key += 1
                continue
            tenant_key = _resolve_tenant_tms_key(db, shipment, configured_key=configured_key)
            if not tenant_key or not resolved_base:
                skipped_missing_key += 1
                continue
            client = TmsClient(
                api_key=tenant_key,
                base_url=resolved_base,
                db=db,
                transport=transport,
            )
            clients_by_hash[shipment.tms_api_key_hash] = client

        attempted += 1
        try:
            await client.record_opt_out(shipment.awb)
            shipment.status = "opted_out"
            db.add(
                ShipmentTimelineEvent(
                    shipment_id=shipment.id,
                    awb=shipment.awb,
                    event_type="opt_out_recorded",
                    actor="opt_out_retry_worker",
                    summary="Pending local STOP opt-out synced to TMS.",
                    metadata_json={"tms_synced": True},
                )
            )
            db.commit()
            synced += 1
        except TmsClientError as exc:
            shipment.opted_out = True
            shipment.status = "opted_out_sync_pending"
            db.commit()
            failed += 1
            logger.warning(
                "Pending opt-out retry failed for %s (%s).",
                shipment.awb,
                type(exc).__name__,
            )

    return {
        "attempted": attempted,
        "synced": synced,
        "failed": failed,
        "skipped_missing_key": skipped_missing_key,
    }


async def run_maintenance_cycle(
    db: Session,
    *,
    tms_client: TmsClient | None = None,
    now_utc: datetime | None = None,
    reminder_delay_minutes: int | None = None,
    trigger_source: str = "external_trigger_unverified",
) -> dict[str, Any]:
    """Run one safe maintenance cycle: reminders/escalation, NDR polling, and STOP retries.

    Concurrency & pooling safety:
    - Always acquires an in-process asyncio.Lock to prevent overlapping cycles in one worker.
    - On PgBouncer / Neon transaction pooler connections (-pooler., pgbouncer=true, etc.),
      session-level advisory locks are unsafe across pooled transactions, so it fails closed
      ("skipped_unsafe_transaction_pooler_lock").
    - On direct PostgreSQL session connections, acquires/releases pg_try_advisory_lock
      on a dedicated AUTOCOMMIT connection separate from the ORM session.
    - On SQLite, multi-worker locking is unsupported; deploy with 1 worker only.
    """
    t0 = time.perf_counter()
    if _MAINTENANCE_LOCK.locked():
        res = {"status": "skipped_in_process_lock"}
        record_integration_event(
            db,
            subsystem="scheduler",
            status="skipped",
            duration_ms=(time.perf_counter() - t0) * 1000.0,
            error_category="skipped_in_process_lock",
            trigger_source=trigger_source,
            details={"concurrency_mode": "in_process_lock"},
            commit=True,
        )
        return res

    async with _MAINTENANCE_LOCK:
        bind = db.get_bind()
        is_postgres = bind is not None and bind.dialect.name == "postgresql"
        lock_conn = None
        pg_locked = False

        if is_postgres:
            url_str = str(getattr(bind, "url", ""))
            if _is_transaction_pooler_url(url_str):
                res = {
                    "status": "skipped_unsafe_transaction_pooler_lock",
                    "reason": "Session advisory locks are unsafe under PgBouncer/Neon transaction pooling.",
                }
                record_integration_event(
                    db,
                    subsystem="scheduler",
                    status="skipped",
                    duration_ms=(time.perf_counter() - t0) * 1000.0,
                    error_category="skipped_unsafe_transaction_pooler_lock",
                    trigger_source=trigger_source,
                    details={"concurrency_mode": "transaction_pooler_blocked"},
                    commit=True,
                )
                return res
            lock_conn = bind.connect().execution_options(isolation_level="AUTOCOMMIT")
            pg_locked = bool(
                lock_conn.execute(
                    text("SELECT pg_try_advisory_lock(:lock_id)"),
                    {"lock_id": _PG_ADVISORY_LOCK_ID},
                ).scalar()
            )
            if not pg_locked:
                lock_conn.close()
                res = {"status": "skipped_pg_advisory_lock"}
                record_integration_event(
                    db,
                    subsystem="scheduler",
                    status="skipped",
                    duration_ms=(time.perf_counter() - t0) * 1000.0,
                    error_category="skipped_pg_advisory_lock",
                    trigger_source=trigger_source,
                    details={"concurrency_mode": "pg_advisory_lock_busy"},
                    commit=True,
                )
                return res

        try:
            # Check freshness inside both locks. Never suppress explicit operator or cron ticks.
            if trigger_source == "internal_worker" and get_settings().MAINTENANCE_TRIGGER_TOKEN.strip():
                if not _maintenance_due(db, now_utc or utc_now()):
                    return {"status": "skipped_recent_success"}
            reminders = process_no_reply_reminders(
                db,
                now_utc=now_utc,
                reminder_delay_minutes=reminder_delay_minutes,
            )

            settings = get_settings()
            base_url = settings.TMS_BASE_URL.strip()
            resolved_tms = tms_client
            if resolved_tms is None:
                api_key = settings.TMS_API_KEY.strip()
                if api_key and base_url:
                    resolved_tms = TmsClient(api_key=api_key, base_url=base_url, db=db)

            if resolved_tms is not None:
                try:
                    polling: dict[str, Any] = await poll_and_reconcile_ndrs(
                        db, resolved_tms, auto_outreach=True, max_pages=4
                    )
                except TmsClientError as exc:
                    polling = {"error": type(exc).__name__}
            else:
                polling = {"skipped": True, "reason": "tms_not_configured"}

            try:
                opt_out_retry: dict[str, Any] = await retry_pending_opt_outs(
                    db,
                    tms_client=tms_client,
                    base_url=base_url,
                )
            except TmsClientError as exc:
                opt_out_retry = {"error": type(exc).__name__}

            concurrency_mode = "pg_advisory_lock" if is_postgres else "single_worker_sqlite"
            elapsed_ms = round((time.perf_counter() - t0) * 1000.0, 2)
            failures_count = (
                (1 if isinstance(polling, dict) and polling.get("error") else 0)
                + (int(opt_out_retry.get("failed", 0)) if isinstance(opt_out_retry, dict) else 0)
                + (1 if isinstance(opt_out_retry, dict) and opt_out_retry.get("error") else 0)
            )
            sched_status = "failed" if failures_count > 0 else "healthy"
            sched_details: dict[str, Any] = {
                "concurrency_mode": concurrency_mode,
                "ndrs_fetched": polling.get("fetched") if isinstance(polling, dict) else None,
                "new_ndrs": polling.get("created") if isinstance(polling, dict) else None,
                "existing_ndrs": polling.get("existing") if isinstance(polling, dict) else None,
                "outreach_started": polling.get("outreach_started", polling.get("outreach_sent")) if isinstance(polling, dict) else None,
                "reminders_sent": reminders.get("reminded") if isinstance(reminders, dict) else None,
                "human_escalations": reminders.get("escalated") if isinstance(reminders, dict) else None,
                "failures": failures_count,
            }
            if isinstance(polling, dict) and not polling.get("error") and not polling.get("skipped"):
                sched_details["last_polling_success_at"] = utc_now().isoformat()

            record_integration_event(
                db,
                subsystem="scheduler",
                status=sched_status,
                duration_ms=elapsed_ms,
                error_category=(
                    str(polling.get("error"))
                    if isinstance(polling, dict) and polling.get("error")
                    else None
                ),
                trigger_source=trigger_source,
                details=sched_details,
                commit=True,
            )

            return {
                "status": "ok",
                "trigger_source": trigger_source,
                "duration_ms": elapsed_ms,
                "concurrency_mode": concurrency_mode,
                "reminders": reminders,
                "polling": polling,
                "opt_out_retry": opt_out_retry,
            }
        finally:
            if lock_conn is not None:
                try:
                    if pg_locked:
                        lock_conn.execute(
                            text("SELECT pg_advisory_unlock(:lock_id)"),
                            {"lock_id": _PG_ADVISORY_LOCK_ID},
                        )
                finally:
                    lock_conn.close()


def _maintenance_due(db: Session, now: datetime) -> bool:
    """Keep the fallback idle when another trigger recently completed a cycle."""
    row = db.get(IntegrationHealthRecord, "scheduler")
    if row is None or row.last_success_at is None:
        return True
    last = row.last_success_at
    if last.tzinfo is None:
        last = last.replace(tzinfo=timezone.utc)
    return now - last >= timedelta(minutes=15)


async def background_maintenance_loop(stop_event: asyncio.Event) -> None:
    """Periodic background loop started only when BACKGROUND_WORKER_ENABLED=true."""
    settings = get_settings()
    interval = max(int(settings.BACKGROUND_POLL_INTERVAL_SECONDS), 30)
    logger.info("Background maintenance worker started (interval=%ss).", interval)

    # Let an external trigger waking this process complete before checking the backlog.
    delay = min(interval, 60) if settings.MAINTENANCE_TRIGGER_TOKEN.strip() else interval
    while not stop_event.is_set():
        try:
            await asyncio.wait_for(stop_event.wait(), timeout=delay)
            break
        except asyncio.TimeoutError:
            pass

        delay = interval
        try:
            with get_session_factory()() as db:
                await run_maintenance_cycle(db, trigger_source="internal_worker")
        except Exception as exc:  # noqa: BLE001
            logger.warning("Background maintenance cycle error: %s", type(exc).__name__)
