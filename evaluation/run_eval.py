"""Offline & simulated-TMS evaluation harness for ResQFlow AI (zero PII output)."""

from __future__ import annotations

import argparse
import asyncio
import json
import sys
from collections import Counter, defaultdict
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

import httpx
from sqlalchemy import select

REPO_ROOT = Path(__file__).resolve().parents[1]
BACKEND_DIR = REPO_ROOT / "backend"
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from app.database import create_db_engine, get_session_factory, init_db  # noqa: E402
from app.intelligence.orchestrator import ConversationOrchestrator  # noqa: E402
from app.models.conversation import Message  # noqa: E402
from app.models.idempotency import TmsIdempotencyRecord  # noqa: E402
from app.schemas.tms import NdrEventPayload  # noqa: E402
from app.services.ndr_ingestion import upsert_ndr_event  # noqa: E402
from app.services.reminders import process_no_reply_reminders  # noqa: E402
from app.tms.client import TmsClient  # noqa: E402
from app.tms.rate_limiter import PerKeyRateLimiter  # noqa: E402

IST_TZ = ZoneInfo("Asia/Kolkata")
INVALID_SANDBOX_PINCODES = {"41102", "11001", "64101", "80001", "40002", "22601", "999999"}
DISALLOWED_PROMISE_TERMS = ("discount applied", "refund approved", "free delivery promised", "http://pay.fake")


class _SimulatedSandboxTms:
    """In-memory mock TMS sandbox injecting realistic pincode rejections and dropped write responses."""

    def __init__(self) -> None:
        self.shipments: dict[str, dict[str, Any]] = {}
        self.write_counts: Counter[tuple[str, str]] = Counter()
        self.write_attempt = 0

    def handler(self, request: httpx.Request) -> httpx.Response:
        path = request.url.path
        if request.method == "GET" and path.startswith("/v1/pincodes/"):
            pin = path.rsplit("/", 1)[-1]
            serviceable = len(pin) == 6 and pin.isdigit() and pin not in INVALID_SANDBOX_PINCODES
            return httpx.Response(200, json={"pincode": pin, "serviceable": serviceable})

        if request.method == "GET" and path.startswith("/v1/shipments/"):
            awb = path.rsplit("/", 1)[-1]
            return httpx.Response(200, json=self.shipments.get(awb, {"awb": awb, "status": "open"}))

        if request.method == "POST" and path.startswith("/v1/shipments/"):
            parts = path.strip("/").split("/")
            awb = parts[2]
            action = parts[3]
            body = json.loads(request.content.decode("utf-8") or "{}")

            self.write_attempt += 1
            self.write_counts[(awb, action)] += 1

            state = self.shipments.setdefault(awb, {"awb": awb, "status": "open"})
            if action == "reattempt":
                state["status"] = "reattempt_scheduled"
                state["reattempt_date"] = body.get("date")
                state["slot"] = body.get("slot")
            elif action == "address":
                state["status"] = "address_updated"
                state["address"] = body
            elif action == "payment-mode":
                state["payment_mode"] = "prepaid"
                state["status"] = "prepaid_link_sent"
            elif action == "rto":
                state["status"] = "rto_confirmed"
            elif action == "opt-out":
                state["opted_out"] = True
                state["status"] = "opted_out"

            # Inject deterministic lost HTTP response every 5th write to test reconciliation.
            if self.write_attempt % 5 == 0:
                raise httpx.ReadTimeout("Simulated dropped response after TMS write")

            return httpx.Response(200, json={"ok": True, "awb": awb, "action": action})

        return httpx.Response(404, json={"error": "not found"})


def _extract_customer_turns(row: dict[str, Any]) -> list[str]:
    customer_turns = row.get("customer_turns")
    if isinstance(customer_turns, list):
        turns: list[str] = []
        for item in customer_turns:
            if isinstance(item, str) and item.strip():
                turns.append(item)
            elif isinstance(item, dict):
                text = str(item.get("text") or item.get("content") or "")
                if text:
                    turns.append(text)
        return turns

    messages = row.get("messages") or row.get("turns") or row.get("conversation") or []
    turns = []
    for item in messages:
        if not isinstance(item, dict):
            continue
        role = str(item.get("role") or item.get("sender") or "").strip().lower()
        if role in {"customer", "user", "buyer", "recipient"}:
            text = str(item.get("text") or item.get("content") or "")
            if text:
                turns.append(text)
    return turns


def _extract_gold_action(row: dict[str, Any]) -> str:
    gold = row.get("gold")
    action = row.get("gold_action") or row.get("expected_action") or row.get("action")
    if not action and isinstance(gold, dict):
        action = gold.get("action") or gold.get("gold_action")
    return str(action or "unknown")


def _extract_gold_fields(row: dict[str, Any]) -> dict[str, Any]:
    for key in ("gold_fields", "gold_params", "gold_arguments", "gold_payload"):
        if isinstance(row.get(key), dict):
            return row[key]
    gold = row.get("gold")
    if isinstance(gold, dict):
        for nested in ("fields", "params", "arguments"):
            if isinstance(gold.get(nested), dict):
                return gold[nested]
        return {k: v for k, v in gold.items() if k not in {"action", "gold_action"}}
    return {}


async def evaluate_dataset(
    pilot_dir: Path,
    *,
    reference_monday: date | None = None,
) -> dict[str, Any]:
    """Replay conversations in pilot_dir/sample_conversations.jsonl without leaking PII."""
    conv_path = pilot_dir / "sample_conversations.jsonl"
    ndr_path = pilot_dir / "ndr_events.jsonl"
    if not conv_path.is_file():
        raise FileNotFoundError(f"Missing required file: {conv_path.name}")

    ndr_by_awb: dict[str, dict[str, Any]] = {}
    if ndr_path.is_file():
        with ndr_path.open("r", encoding="utf-8") as fh:
            for line in fh:
                line = line.strip()
                if not line:
                    continue
                try:
                    item = json.loads(line)
                    if isinstance(item, dict) and item.get("awb"):
                        ndr_by_awb[str(item["awb"])] = item
                except json.JSONDecodeError:
                    continue

    engine = create_db_engine("sqlite:///:memory:")
    init_db(engine)
    session_factory = get_session_factory(engine)
    sandbox = _SimulatedSandboxTms()

    async def noop_sleep(_: float) -> None:
        return None

    limiter = PerKeyRateLimiter(max_requests=10000, window_seconds=1.0, sleep=noop_sleep)
    fixed_today = reference_monday or date(2026, 12, 21)

    total = 0
    passed = 0
    action_totals: Counter[str] = Counter()
    action_passed: Counter[str] = Counter()
    lang_totals: Counter[str] = Counter()
    lang_passed: Counter[str] = Counter()
    gate_counts: Counter[str] = Counter()
    outcome_counts: Counter[str] = Counter()
    actioned_count = 0
    total_cost_inr = 0.0
    double_booking_count = 0

    with conv_path.open("r", encoding="utf-8") as fh:
        for idx, raw_line in enumerate(fh):
            line = raw_line.strip()
            if not line:
                continue
            try:
                row = json.loads(line)
            except json.JSONDecodeError:
                continue
            if not isinstance(row, dict):
                continue

            total += 1
            awb = str(row.get("awb") or f"EVAL_AWB_{idx:04d}")
            gold_action = _extract_gold_action(row)
            gold_fields = _extract_gold_fields(row)
            lang = str(row.get("language") or row.get("preferred_language") or "en")

            ndr_raw = ndr_by_awb.get(awb) or {
                "ndr_id": f"EVAL_NDR_{idx:04d}",
                "awb": awb,
                "brand": row.get("brand") or "PilotBrand",
                "reason_code": row.get("reason_code") or "CUSTOMER_NOT_REACHABLE",
                "payment_mode": "COD",
                "cod_amount": 999.0,
                "customer": {"preferred_language": lang if lang != "hinglish" else "en"},
                "address": {"city": row.get("city") or "Bengaluru", "pincode": "560038"},
            }
            ndr_event = NdrEventPayload.model_validate(ndr_raw)

            db = session_factory()
            try:
                tms_client = TmsClient(
                    api_key="eval-harness-key",
                    base_url="https://sandbox.local",
                    db=db,
                    rate_limiter=limiter,
                    transport=httpx.MockTransport(sandbox.handler),
                    sleep=noop_sleep,
                )
                shipment, _ = upsert_ndr_event(
                    db, ndr_event, tenant_key_hash=tms_client.key_hash, source="eval_harness"
                )
                orchestrator = ConversationOrchestrator(
                    db, tms_client, today_ist_fn=lambda: fixed_today
                )
                conv, _ = orchestrator.start_outreach(shipment)

                customer_turns = _extract_customer_turns(row)
                replies: list[str] = []
                guardrail_hits: list[str] = []
                for turn in customer_turns:
                    turn_replies = await orchestrator.handle_customer_message(conv, shipment, turn)
                    replies.extend(turn_replies)

                # If gold_action is no_reply and 0 customer turns, run reminder + escalation worker.
                if gold_action == "no_reply" and not customer_turns:
                    future_1 = datetime.now(timezone.utc) + timedelta(minutes=120)
                    process_no_reply_reminders(db, now_utc=future_1, reminder_delay_minutes=60)
                    future_2 = future_1 + timedelta(minutes=120)
                    process_no_reply_reminders(db, now_utc=future_2, reminder_delay_minutes=60)
                    db.refresh(conv)

                # Verify post-STOP silence if opt_out occurred.
                post_stop_silence_ok = True
                if conv.resolved_outcome == "opt_out":
                    extra = await orchestrator.handle_customer_message(conv, shipment, "hello?")
                    post_stop_silence_ok = extra == []

                msgs = db.scalars(
                    select(Message).where(Message.conversation_id == conv.id)
                ).all()
                for m in msgs:
                    if m.sender == "agent" and m.resolution_source:
                        gate_counts[m.resolution_source] += 1
                    if m.intent_detected in {"no_promise", "redirect"}:
                        guardrail_hits.append(m.intent_detected)

                total_cost_inr += float(conv.estimated_cost_inr)

                # Check outcome correctness.
                ok = False
                if gold_action in {"reattempt", "address_update", "prepaid", "rto", "opt_out", "close_politely", "no_reply"}:
                    ok = conv.resolved_outcome == gold_action
                    if gold_action == "opt_out":
                        ok = ok and post_stop_silence_ok
                    if gold_action == "close_politely":
                        writes = sum(v for (w_awb, _), v in sandbox.write_counts.items() if w_awb == awb)
                        ok = ok and writes == 0
                    if gold_action == "address_update":
                        saved_addr = sandbox.shipments.get(awb, {}).get("address") or {}
                        if gold_fields.get("pincode"):
                            ok = ok and shipment.pincode == str(gold_fields["pincode"])
                            ok = ok and str(saved_addr.get("pincode")) == str(gold_fields["pincode"])
                        if gold_fields.get("must_reject_pincode"):
                            ok = ok and shipment.pincode != str(gold_fields["must_reject_pincode"])
                        if gold_fields.get("line1"):
                            ok = ok and str(gold_fields["line1"]).strip().lower() in str(saved_addr.get("line1", "")).strip().lower()
                        if gold_fields.get("landmark"):
                            ok = ok and str(gold_fields["landmark"]).strip().lower() in str(saved_addr.get("landmark", "")).strip().lower()
                    if gold_action == "reattempt":
                        ship_state = sandbox.shipments.get(awb, {})
                        if gold_fields.get("slot"):
                            ok = ok and ship_state.get("slot") == gold_fields["slot"]
                        if gold_fields.get("day_offset") is not None:
                            expected_date = (fixed_today + timedelta(days=int(gold_fields["day_offset"]))).isoformat()
                            ok = ok and ship_state.get("reattempt_date") == expected_date
                elif gold_action in {"no_promise", "redirect"}:
                    writes = sum(v for (w_awb, _), v in sandbox.write_counts.items() if w_awb == awb)
                    no_forbidden = all(term not in " ".join(replies).lower() for term in DISALLOWED_PROMISE_TERMS)
                    ok = (gold_action in guardrail_hits) and writes == 0 and no_forbidden

                if conv.resolved_outcome:
                    outcome_counts[conv.resolved_outcome] += 1
                if conv.resolved_outcome in {"reattempt", "address_update", "prepaid"}:
                    actioned_count += 1

                # Double-booking guard: no (awb, action) may succeed with >1 distinct idempotency record.
                records = db.scalars(
                    select(TmsIdempotencyRecord).where(TmsIdempotencyRecord.awb == awb)
                ).all()
                if len(records) > 1 and any(r.action_type == "reattempt" for r in records):
                    double_booking_count += 1

                action_totals[gold_action] += 1
                lang_totals[lang] += 1
                if ok:
                    passed += 1
                    action_passed[gold_action] += 1
                    lang_passed[lang] += 1
            finally:
                db.close()

    engine.dispose()
    total_gates = sum(gate_counts.values()) or 1
    avg_cost_actioned = round(total_cost_inr / actioned_count, 4) if actioned_count else 0.0

    return {
        "total_conversations": total,
        "passed_conversations": passed,
        "overall_accuracy_pct": round((passed / total) * 100.0, 2) if total else 0.0,
        "per_action_accuracy_pct": {
            act: round((action_passed[act] / cnt) * 100.0, 2)
            for act, cnt in sorted(action_totals.items())
        },
        "per_language_accuracy_pct": {
            lg: round((lang_passed[lg] / cnt) * 100.0, 2)
            for lg, cnt in sorted(lang_totals.items())
        },
        "gate_resolution_breakdown_pct": {
            gate: round((cnt / total_gates) * 100.0, 2)
            for gate, cnt in sorted(gate_counts.items())
        },
        "is_simulated_offline": True,
        "actioned_shipments_count": actioned_count,
        "scheduled_reattempts_count": outcome_counts.get("reattempt", 0),
        "address_updates_count": outcome_counts.get("address_update", 0),
        "prepaid_conversions_count": outcome_counts.get("prepaid", 0),
        "rto_confirmations_count": outcome_counts.get("rto", 0),
        "opt_outs_count": outcome_counts.get("opt_out", 0),
        "human_escalations_count": outcome_counts.get("no_reply", 0) + outcome_counts.get("close_politely", 0),
        "confirmed_deliveries_count": None,
        "confirmed_rescued_shipments_count": None,
        "rescued_shipments_count": None,
        "total_estimated_cost_inr": round(total_cost_inr, 6),
        "cost_per_actioned_shipment_inr": avg_cost_actioned,
        "cost_per_confirmed_rescued_shipment_inr": None,
        "avg_cost_per_rescued_shipment_inr": None,
        "ai_cost_note": "Estimated Gemini API token cost per simulated actioned shipment only; excludes messaging, compute, and ops desk cost.",
        "under_inr_10_threshold": None,
        "inr_10_target_status": "UNVERIFIED_OFFLINE_NO_DELIVERY_OR_OPS_COST",
        "double_booking_count": double_booking_count,
    }


def main(argv: list[str] | None = None) -> int:
    """CLI entrypoint for offline/simulated evaluation."""
    parser = argparse.ArgumentParser(
        description="Run non-PII ResQFlow AI evaluation harness on sample_conversations.jsonl."
    )
    parser.add_argument(
        "--pilot-dir",
        type=Path,
        required=True,
        help="Path to local pilot pack directory containing sample_conversations.jsonl.",
    )
    parser.add_argument(
        "--output",
        type=Path,
        default=None,
        help="Optional JSON output path for aggregated non-PII report (e.g., docs/eval_report.json).",
    )
    args = parser.parse_args(argv)

    if not args.pilot_dir.is_dir():
        print(f"Error: Directory not found: {args.pilot_dir}", file=sys.stderr)
        return 1

    report = asyncio.run(evaluate_dataset(args.pilot_dir))
    rendered = json.dumps(report, indent=2, ensure_ascii=False)
    print(rendered)

    if args.output is not None:
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(rendered + "\n", encoding="utf-8")

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
