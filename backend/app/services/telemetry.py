"""Privacy-safe telemetry helpers for Gemini, TMS, Scheduler, and DB observability."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from typing import Any

from sqlalchemy import func, select, text
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from ..models.conversation import Conversation, Message
from ..models.idempotency import TmsIdempotencyRecord
from ..models.telemetry import IntegrationHealthRecord
from ..models.shipment import utc_now
from ..safety.pii import get_safe_logger

logger = get_safe_logger(__name__)

STALE_EVIDENCE_HOURS = 24


def _ensure_utc(dt: datetime | None) -> datetime | None:
    if dt is None:
        return None
    if dt.tzinfo is None:
        return dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)


def _is_stale(dt: datetime | None, *, now: datetime | None = None, hours: int = STALE_EVIDENCE_HOURS) -> bool:
    norm = _ensure_utc(dt)
    if norm is None:
        return False
    ref = _ensure_utc(now) or utc_now()
    # Future clock skew beyond 5 min cannot be treated as fresh or stale; handled by caller.
    if norm > ref + timedelta(minutes=5):
        return True
    return (ref - norm) > timedelta(hours=hours)


def _ensure_health_row(db: Session, subsystem: str) -> IntegrationHealthRecord:
    """Safely fetch or create a telemetry row across SQLite and concurrent PostgreSQL sessions."""
    existing_new = next(
        (
            obj
            for obj in db.new
            if isinstance(obj, IntegrationHealthRecord) and obj.subsystem == subsystem
        ),
        None,
    )
    if existing_new is not None:
        return existing_new

    row = db.get(IntegrationHealthRecord, subsystem)
    if row is not None:
        return row

    bind = db.get_bind()
    dialect = bind.dialect.name if bind is not None else "sqlite"
    if dialect == "postgresql":
        with db.begin_nested():
            db.execute(
                pg_insert(IntegrationHealthRecord)
                .values(
                    subsystem=subsystem,
                    last_status="never_verified",
                    total_attempts=0,
                    total_successes=0,
                    total_failures=0,
                    total_rate_limits=0,
                    details_json={},
                )
                .on_conflict_do_nothing(index_elements=["subsystem"])
            )
        row = db.get(IntegrationHealthRecord, subsystem)
        if row is not None:
            return row

    candidate = IntegrationHealthRecord(
        subsystem=subsystem,
        last_status="never_verified",
        total_attempts=0,
        total_successes=0,
        total_failures=0,
        total_rate_limits=0,
        details_json={},
    )
    try:
        with db.begin_nested():
            db.add(candidate)
            db.flush()
        return candidate
    except IntegrityError:
        row = db.get(IntegrationHealthRecord, subsystem)
        if row is None:
            raise
        return row


def record_integration_event(
    db: Session | None,
    *,
    subsystem: str,
    status: str,
    duration_ms: float | None = None,
    error_category: str | None = None,
    trigger_source: str | None = None,
    rate_limited: bool = False,
    retry_increment: int = 0,
    details: dict[str, Any] | None = None,
    commit: bool = False,
) -> None:
    """Record a sanitized attempt/outcome for a subsystem without storing secrets or PII."""
    if db is None:
        return
    try:
        now = utc_now()
        row = _ensure_health_row(db, subsystem)

        row.last_attempt_at = now
        row.total_attempts = int(row.total_attempts or 0) + 1
        row.last_status = status

        if duration_ms is not None:
            row.last_duration_ms = round(float(duration_ms), 2)
        if trigger_source is not None:
            row.last_trigger_source = trigger_source[:64]

        existing_details = dict(row.details_json or {})
        if retry_increment:
            existing_details["total_retries"] = int(existing_details.get("total_retries", 0)) + retry_increment
        if details:
            existing_details.update(details)
        row.details_json = existing_details

        if rate_limited:
            row.total_rate_limits = int(row.total_rate_limits or 0) + 1
            existing_details["last_rate_limit_at"] = now.isoformat()
            row.details_json = existing_details

        if status == "healthy":
            row.last_success_at = now
            row.last_error_category = None
            row.total_successes = int(row.total_successes or 0) + 1
        elif status in {"failed", "rate_limited", "unavailable"}:
            row.last_failure_at = now
            row.last_error_category = (error_category or status)[:64]
            row.total_failures = int(row.total_failures or 0) + 1
        elif status == "skipped":
            if error_category:
                row.last_error_category = error_category[:64]

        if commit:
            db.commit()
    except Exception as exc:  # noqa: BLE001
        logger.warning("Telemetry persistence skipped for %s: %s", subsystem, type(exc).__name__)


def probe_database_health(db: Session, *, dialect: str, configured: bool) -> dict[str, Any]:
    """Run an inexpensive read-only SQL check (SELECT 1) and measure latency."""
    import time

    now = utc_now()
    t0 = time.perf_counter()
    try:
        db.execute(text("SELECT 1")).scalar()
        latency_ms = round((time.perf_counter() - t0) * 1000.0, 2)
        return {
            "provider": "Neon PostgreSQL" if dialect == "postgresql" else f"Local {dialect.upper()}",
            "dialect": dialect,
            "configured": configured,
            "connected": True,
            "status": "recently_verified",
            "latency_ms": latency_ms,
            "last_verified_at": now.isoformat(),
            "error_category": None,
        }
    except Exception as exc:  # noqa: BLE001
        latency_ms = round((time.perf_counter() - t0) * 1000.0, 2)
        return {
            "provider": "Neon PostgreSQL" if dialect == "postgresql" else f"Local {dialect.upper()}",
            "dialect": dialect,
            "configured": configured,
            "connected": False,
            "status": "failed",
            "latency_ms": latency_ms,
            "last_verified_at": None,
            "error_category": type(exc).__name__,
        }


def _classify_provider_state(
    *,
    configured: bool,
    record: IntegrationHealthRecord | None,
    fallback_success_at: datetime | None = None,
    has_unverified_historical_activity: bool = False,
    neutral_empty_status: str | None = None,
    now: datetime | None = None,
) -> tuple[str, bool]:
    ref = _ensure_utc(now) or utc_now()
    if not configured:
        return "unavailable", False

    if record is None or record.last_attempt_at is None:
        fb_utc = _ensure_utc(fallback_success_at)
        if fb_utc is not None:
            if fb_utc > ref + timedelta(minutes=5):
                return "historical_timestamp_unavailable", False
            if _is_stale(fb_utc, now=ref):
                return "stale_evidence", True
            return "recently_successful", False
        if has_unverified_historical_activity:
            return "historical_timestamp_unavailable", False
        if neutral_empty_status:
            return neutral_empty_status, False
        return "configured_unverified", False

    last_attempt = _ensure_utc(record.last_attempt_at)
    last_success = _ensure_utc(record.last_success_at)
    last_failure = _ensure_utc(record.last_failure_at)

    # Prefer recorded telemetry success timestamp; fall back safely if historical write ts is newer.
    effective_success = last_success
    fb_utc = _ensure_utc(fallback_success_at)
    if fb_utc is not None and fb_utc <= ref + timedelta(minutes=5):
        if effective_success is None or fb_utc > effective_success:
            effective_success = fb_utc

    ref_ts = effective_success or last_attempt
    if ref_ts is not None and ref_ts > ref + timedelta(minutes=5):
        return "historical_timestamp_unavailable", False
    stale = _is_stale(ref_ts, now=ref)

    if (
        record.last_status == "rate_limited"
        and last_failure
        and (effective_success is None or last_failure >= effective_success)
    ):
        return "rate_limited", stale
    if (
        record.last_status in {"failed", "unavailable"}
        and last_failure
        and (effective_success is None or last_failure >= effective_success)
    ):
        return "last_attempt_failed", stale
    if effective_success is not None:
        if _is_stale(effective_success, now=ref):
            return "stale_evidence", True
        return "recently_successful", False
    return "configured_unverified", stale


def build_integrations_health_report(
    db: Session,
    *,
    settings: Any,
    gemini_info: dict[str, Any],
    db_dialect: str,
) -> dict[str, Any]:
    """Assemble full sanitized observability diagnostics across DB, Gemini, TMS, and Scheduler."""
    now = utc_now()
    db_health = probe_database_health(
        db,
        dialect=db_dialect,
        configured=bool(settings.DATABASE_URL.strip()),
    )

    records = {
        r.subsystem: r
        for r in db.scalars(select(IntegrationHealthRecord)).all()
    }

    # Conversation & Idempotency aggregate evidence (already persisted without altering prod schema)
    conv_llm_calls = int(
        db.scalar(select(func.coalesce(func.sum(Conversation.llm_calls_count), 0))) or 0
    )
    conv_llm_cost = round(
        float(db.scalar(select(func.coalesce(func.sum(Conversation.estimated_cost_inr), 0.0))) or 0.0),
        6,
    )
    successful_llm_replies = int(
        db.scalar(
            select(func.count())
            .select_from(Message)
            .where(Message.sender == "agent", Message.resolution_source == "llm")
        )
        or 0
    )

    idem_rows = db.scalars(select(TmsIdempotencyRecord)).all()
    write_success_rows = [r for r in idem_rows if r.status in {"succeeded", "reconciled"}]
    write_fail_rows = [r for r in idem_rows if r.status in {"failed_permanent", "pending"}]
    reconciled_rows = [r for r in idem_rows if r.status == "reconciled"]
    last_idem_success_dt = max(
        (_ensure_utc(r.updated_at or r.created_at) for r in write_success_rows if (r.updated_at or r.created_at)),
        default=None,
    )
    last_reconcile_dt = max(
        (_ensure_utc(r.updated_at or r.created_at) for r in reconciled_rows if (r.updated_at or r.created_at)),
        default=None,
    )

    # Gemini observability (never infer provider health from API key presence or invocation count alone)
    gem_rec = records.get("gemini")
    gem_state, gem_stale = _classify_provider_state(
        configured=bool(gemini_info.get("configured")),
        record=gem_rec,
        has_unverified_historical_activity=conv_llm_calls > 0,
        now=now,
    )
    gem_details = dict(gem_rec.details_json or {}) if gem_rec else {}
    verified_gem_attempts = int(gem_rec.total_attempts) if gem_rec else 0
    verified_gem_successes = int(gem_rec.total_successes) if gem_rec else 0
    verified_gem_failures = int(gem_rec.total_failures) if gem_rec else 0
    verified_gem_rate_limits = int(gem_rec.total_rate_limits) if gem_rec else 0
    gemini_health = {
        "configured": bool(gemini_info.get("configured")),
        "model": gemini_info.get("model"),
        "model_source": gemini_info.get("source"),
        "status": gem_state,
        "stale": gem_stale,
        "last_attempted_at": _ensure_utc(gem_rec.last_attempt_at).isoformat() if gem_rec and gem_rec.last_attempt_at else None,
        "last_success_at": _ensure_utc(gem_rec.last_success_at).isoformat() if gem_rec and gem_rec.last_success_at else None,
        "last_failure_at": _ensure_utc(gem_rec.last_failure_at).isoformat() if gem_rec and gem_rec.last_failure_at else None,
        "total_recorded_attempts": verified_gem_attempts,
        "verified_successful_calls": verified_gem_successes,
        "successful_calls": verified_gem_successes,
        "failed_calls": verified_gem_failures,
        "rate_limited_calls": verified_gem_rate_limits,
        "historical_invocations_db": conv_llm_calls,
        "fallback_invocations_db": conv_llm_calls,
        "successful_ai_replies_db": successful_llm_replies,
        "non_reply_or_rejected_calls_db": max(conv_llm_calls - successful_llm_replies, 0),
        "estimated_cost_inr": round(float(gem_details.get("total_cost_inr", conv_llm_cost)), 6),
        "last_error_category": gem_rec.last_error_category if gem_rec else None,
        "telemetry_note": (
            "Separates verified provider telemetry (UTC timestamps) from historical DB invocation counts; makes zero live dashboard probe calls."
        ),
    }

    # Official TMS observability: strictly separate read, write, and reconciliation
    tms_read_rec = records.get("tms_read")
    tms_write_rec = records.get("tms_write")
    tms_rec_rec = records.get("tms_reconcile")

    tms_configured_default = bool(settings.TMS_BASE_URL.strip() and settings.TMS_API_KEY.strip())
    tms_base_only = bool(settings.TMS_BASE_URL.strip())
    read_state, read_stale = _classify_provider_state(
        configured=tms_base_only,
        record=tms_read_rec,
        now=now,
    )
    write_state, write_stale = _classify_provider_state(
        configured=tms_base_only,
        record=tms_write_rec,
        fallback_success_at=last_idem_success_dt,
        has_unverified_historical_activity=bool(write_success_rows),
        now=now,
    )
    rec_state, rec_stale = _classify_provider_state(
        configured=tms_base_only,
        record=tms_rec_rec,
        fallback_success_at=last_reconcile_dt,
        has_unverified_historical_activity=bool(reconciled_rows),
        neutral_empty_status="no_reconciliation_recorded",
        now=now,
    )

    # Compute effective TMS write timestamp safely without letting future timestamps show fresh
    raw_write_ts = (
        _ensure_utc(tms_write_rec.last_success_at)
        if tms_write_rec and tms_write_rec.last_success_at
        else last_idem_success_dt
    )
    if raw_write_ts and last_idem_success_dt and last_idem_success_dt <= now + timedelta(minutes=5):
        if raw_write_ts < last_idem_success_dt:
            raw_write_ts = last_idem_success_dt
    effective_write_ts_iso = (
        raw_write_ts.isoformat()
        if raw_write_ts is not None and raw_write_ts <= now + timedelta(minutes=5)
        else None
    )

    write_details = dict(tms_write_rec.details_json or {}) if tms_write_rec else {}
    read_details = dict(tms_read_rec.details_json or {}) if tms_read_rec else {}
    tms_health = {
        "base_url_configured": tms_base_only,
        "default_tenant_key_configured": tms_configured_default,
        "per_request_judge_keys_supported": tms_base_only,
        "read_connectivity": {
            "status": read_state,
            "stale": read_stale,
            "last_success_at": _ensure_utc(tms_read_rec.last_success_at).isoformat() if tms_read_rec and tms_read_rec.last_success_at else None,
            "last_attempt_at": _ensure_utc(tms_read_rec.last_attempt_at).isoformat() if tms_read_rec and tms_read_rec.last_attempt_at else None,
            "recent_failures": int(tms_read_rec.total_failures) if tms_read_rec else 0,
            "retry_count": int(read_details.get("total_retries", 0)),
            "last_rate_limit_at": read_details.get("last_rate_limit_at"),
            "last_error_category": tms_read_rec.last_error_category if tms_read_rec else None,
        },
        "write_connectivity": {
            "status": write_state,
            "stale": write_stale,
            "last_success_at": effective_write_ts_iso,
            "last_attempt_at": _ensure_utc(tms_write_rec.last_attempt_at).isoformat() if tms_write_rec and tms_write_rec.last_attempt_at else None,
            "persisted_succeeded_writes": len(write_success_rows),
            "persisted_failed_or_pending_writes": len(write_fail_rows),
            "recent_failures": int(tms_write_rec.total_failures) if tms_write_rec else len(write_fail_rows),
            "retry_count": int(write_details.get("total_retries", 0)),
            "last_rate_limit_at": write_details.get("last_rate_limit_at"),
            "last_error_category": tms_write_rec.last_error_category if tms_write_rec else None,
        },
        "reconciliation": {
            "status": rec_state,
            "stale": rec_stale,
            "last_success_at": (
                _ensure_utc(tms_rec_rec.last_success_at).isoformat()
                if tms_rec_rec and tms_rec_rec.last_success_at
                else (last_reconcile_dt.isoformat() if last_reconcile_dt else None)
            ),
            "persisted_reconciled_count": len(reconciled_rows),
        },
    }

    # Scheduler / External Cron & Webhook mode
    sched_rec = records.get("scheduler")
    sched_details = dict(sched_rec.details_json or {}) if sched_rec else {}
    sched_stale = _is_stale(sched_rec.last_success_at if sched_rec else None, now=now)
    sched_trigger = (sched_rec.last_trigger_source if sched_rec else None) or "none_recorded"
    is_auto_cron = sched_trigger == "github_actions_schedule"
    sched_status = "never_verified"
    if sched_rec and sched_rec.last_attempt_at:
        if sched_rec.last_status == "skipped":
            sched_status = "skipped"
        elif sched_rec.last_status == "failed":
            sched_status = "failed"
        elif sched_rec.last_success_at:
            if not is_auto_cron and sched_trigger in {"github_actions_manual", "github_actions_workflow_dispatch"}:
                sched_status = "manual_only_schedule_unverified"
            else:
                sched_status = "stale_evidence" if sched_stale else "recently_successful"

    scheduler_health = {
        "automation_method": "External scheduler (GitHub Actions / Cron endpoint)",
        "internal_worker_enabled": bool(settings.BACKGROUND_WORKER_ENABLED),
        "internal_worker_status": "active" if settings.BACKGROUND_WORKER_ENABLED else "disabled_by_design",
        "external_trigger_configured": bool(settings.MAINTENANCE_TRIGGER_TOKEN.strip()),
        "configured_schedule": "Cron 7,22,37,52 * * * * (GitHub Actions schedule; best-effort cadence, not guaranteed exact interval)" if bool(settings.MAINTENANCE_TRIGGER_TOKEN.strip()) else "Unconfigured / manual only",
        "status": sched_status,
        "automatic_schedule_verified": bool(is_auto_cron and sched_rec and sched_rec.last_success_at and not sched_stale),
        "stale": sched_stale,
        "last_request_at": _ensure_utc(sched_rec.last_attempt_at).isoformat() if sched_rec and sched_rec.last_attempt_at else None,
        "last_success_at": _ensure_utc(sched_rec.last_success_at).isoformat() if sched_rec and sched_rec.last_success_at else None,
        "last_duration_ms": sched_rec.last_duration_ms if sched_rec else None,
        "last_trigger_source": sched_trigger,
        "last_error_category": sched_rec.last_error_category if sched_rec else None,
        "concurrency_mode": sched_details.get("concurrency_mode") or "unknown",
        "last_counts": {
            "ndrs_fetched": sched_details.get("ndrs_fetched"),
            "new_ndrs": sched_details.get("new_ndrs"),
            "existing_ndrs": sched_details.get("existing_ndrs"),
            "outreach_started": sched_details.get("outreach_started"),
            "reminders_sent": sched_details.get("reminders_sent"),
            "human_escalations": sched_details.get("human_escalations"),
            "failures": sched_details.get("failures"),
        },
    }

    polling_recent = bool(
        tms_read_rec
        and tms_read_rec.last_success_at
        and not _is_stale(tms_read_rec.last_success_at, now=now)
    ) or bool(
        sched_rec
        and sched_rec.last_success_at
        and (sched_details.get("ndrs_fetched") or 0) > 0
        and not _is_stale(sched_rec.last_success_at, now=now)
    )
    last_polling_at = None
    if sched_details.get("last_polling_success_at"):
        last_polling_at = sched_details.get("last_polling_success_at")
    elif tms_read_rec and tms_read_rec.last_success_at:
        last_polling_at = _ensure_utc(tms_read_rec.last_success_at).isoformat()

    ingestion_health = {
        "mode": "Polling",
        "polling_status": "polling_active" if polling_recent else "idle_or_unverified",
        "last_successful_polling_at": last_polling_at,
        "webhook_enabled": bool(settings.TMS_WEBHOOK_ENABLED),
        "webhook_status": "configured" if settings.TMS_WEBHOOK_ENABLED else "disabled_by_design",
    }

    return {
        "checked_at": now.isoformat(),
        "database": db_health,
        "gemini": gemini_health,
        "tms": tms_health,
        "scheduler": scheduler_health,
        "ingestion": ingestion_health,
    }
