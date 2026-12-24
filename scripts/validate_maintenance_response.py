"""Validate POST /api/maintenance/tick JSON responses without printing PII or secrets."""

from __future__ import annotations

import argparse
import json
from pathlib import Path
import sys
from typing import Any


def validate_maintenance_payload(
    payload: Any,
    *,
    trigger_event: str = "unknown",
) -> tuple[int, str]:
    """Validate maintenance JSON response and return (exit_code, sanitized_markdown_summary)."""
    if not isinstance(payload, dict):
        return 1, "## ResQFlow Maintenance Failed\n\n- Error: Response JSON is not an object.\n"

    status_val = str(payload.get("status") or "").strip()
    if status_val == "skipped_unsafe_transaction_pooler_lock":
        md = (
            "## ResQFlow Maintenance Blocked (Unsafe Pooler Lock)\n\n"
            "- Status: `skipped_unsafe_transaction_pooler_lock`\n"
            "- Action required: Use a direct PostgreSQL session connection string for safe `pg_try_advisory_lock`.\n"
        )
        return 1, md

    if status_val in {"skipped_pg_advisory_lock", "skipped_in_process_lock"}:
        md = (
            "## ResQFlow Maintenance Skipped (Overlap Lock Active)\n\n"
            f"- Trigger event: `{trigger_event}`\n"
            f"- Status: `{status_val}`\n"
            "- Result: Concurrent run skipped safely; no duplicate polling or reminders executed.\n"
        )
        return 0, md

    if status_val != "ok":
        md = (
            "## ResQFlow Maintenance Failed\n\n"
            f"- Trigger event: `{trigger_event}`\n"
            f"- Unexpected status: `{status_val or 'missing'}`\n"
        )
        return 1, md

    polling = payload.get("polling")
    reminders = payload.get("reminders")
    opt_out_retry = payload.get("opt_out_retry")

    if not isinstance(polling, dict) or not isinstance(reminders, dict) or not isinstance(opt_out_retry, dict):
        return 1, "## ResQFlow Maintenance Failed\n\n- Error: Missing `polling`, `reminders`, or `opt_out_retry` section.\n"

    errors: list[str] = []
    if polling.get("error"):
        errors.append(f"polling:{polling.get('error')}")
    if reminders.get("error"):
        errors.append(f"reminders:{reminders.get('error')}")
    if opt_out_retry.get("error"):
        errors.append(f"opt_out_retry:{opt_out_retry.get('error')}")
    if int(opt_out_retry.get("failed", 0) or 0) > 0:
        errors.append(f"opt_out_retry_failed:{opt_out_retry.get('failed')}")

    concurrency_mode = str(payload.get("concurrency_mode") or "unknown")
    duration_ms = payload.get("duration_ms")
    lines = [
        "## ResQFlow Maintenance Summary",
        "",
        f"- **Trigger Event:** `{trigger_event}`",
        f"- **Trigger Source Recorded:** `{payload.get('trigger_source', 'unknown')}`",
        f"- **Status:** `{'ok_with_errors' if errors else 'ok'}`",
        f"- **Concurrency Lock:** `{concurrency_mode}`",
        f"- **Duration (ms):** `{duration_ms if duration_ms is not None else 'N/A'}`",
        "",
        "| Stage | Aggregate Metrics |",
        "| :--- | :--- |",
        f"| **Polling** | fetched={polling.get('fetched', 0)}, created={polling.get('created', 0)}, existing={polling.get('existing', 0)}, outreach={polling.get('outreach_started', polling.get('outreach_sent', 0))}, skipped={polling.get('skipped', False)} |",
        f"| **Reminders** | checked={reminders.get('checked', 0)}, reminded={reminders.get('reminded', 0)}, escalated={reminders.get('escalated', 0)} |",
        f"| **Pending STOP Retries** | attempted={opt_out_retry.get('attempted', 0)}, synced={opt_out_retry.get('synced', 0)}, failed={opt_out_retry.get('failed', 0)}, skipped_missing_key={opt_out_retry.get('skipped_missing_key', 0)} |",
        "",
    ]
    if errors:
        lines.append(f"- **Detected Errors:** `{', '.join(errors)}`")
        return 1, "\n".join(lines) + "\n"
    return 0, "\n".join(lines) + "\n"


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("response_file", type=Path)
    parser.add_argument("--summary-file", type=Path, default=None)
    parser.add_argument("--trigger-event", default="unknown")
    args = parser.parse_args(argv)

    try:
        raw = args.response_file.read_text(encoding="utf-8")
        payload = json.loads(raw)
    except Exception as exc:  # noqa: BLE001
        summary = f"## ResQFlow Maintenance Failed\n\n- Invalid JSON response ({type(exc).__name__}).\n"
        if args.summary_file:
            args.summary_file.parent.mkdir(parents=True, exist_ok=True)
            with args.summary_file.open("a", encoding="utf-8") as fh:
                fh.write(summary)
        print(summary, file=sys.stderr)
        return 1

    rc, summary = validate_maintenance_payload(payload, trigger_event=args.trigger_event)
    if args.summary_file:
        args.summary_file.parent.mkdir(parents=True, exist_ok=True)
        with args.summary_file.open("a", encoding="utf-8") as fh:
            fh.write(summary)
    print(summary)
    return rc


if __name__ == "__main__":
    raise SystemExit(main())
