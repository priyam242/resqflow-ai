"""Phase 8H-C Differential Equivalence Test Suite across Core, Demo, Ops, and Eval Adapters."""

from __future__ import annotations

import argparse
import asyncio
from datetime import datetime
import json
from pathlib import Path
import sys
from typing import Any
from zoneinfo import ZoneInfo

from fastapi.testclient import TestClient
import httpx
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

BACKEND_DIR = Path(__file__).resolve().parents[1] / "backend"
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from app.api.demo_routes import _RATE_BUCKETS  # noqa: E402
from app.conversation.adapters.demo_repository import DemoSessionStore  # noqa: E402
from app.conversation.domain.events import BrandPolicySnapshot, BusinessClock, CustomerEvent  # noqa: E402
from app.conversation.domain.state import ConversationContextModel, ConversationStage, to_legacy_state  # noqa: E402
from app.conversation.engine.interpretation import build_rule_or_kb_interpretation  # noqa: E402
from app.conversation.engine.processor import process_turn  # noqa: E402
from app.database import Base  # noqa: E402
from app.intelligence.orchestrator import ConversationOrchestrator  # noqa: E402
from app.models.idempotency import TmsIdempotencyRecord  # noqa: E402
from app.models.shipment import Shipment  # noqa: E402
from app.tms.client import TmsClient  # noqa: E402

IST_TZ = ZoneInfo("Asia/Kolkata")
FROZEN_NOW = datetime(2026, 12, 24, 9, 0, tzinfo=IST_TZ)

_DIFF_SCENARIOS: list[dict[str, Any]] = [
    {"id": "DIFF_01", "turns": ["kal shaam", "yes"], "lang": "hinglish"},
    {"id": "DIFF_02", "turns": ["parso subah 10 baje", "haan"], "lang": "hinglish"},
    {"id": "DIFF_03", "turns": ["kal 9 am nahi 6 pm", "yes"], "lang": "hinglish"},
    {"id": "DIFF_04", "turns": ["kal 7 pm nahi 9 am", "yes"], "lang": "hinglish"},
    {"id": "DIFF_05", "turns": ["Friday nahi Saturday evening", "yes"], "lang": "hinglish"},
    {"id": "DIFF_06", "turns": ["kal", "shaam", "nahi parso subah", "yes"], "lang": "hinglish"},
    {"id": "DIFF_07", "turns": ["kal morning", "yes", "yes"], "lang": "hinglish"},
    {"id": "DIFF_08", "turns": ["kal morning", "yes", "kal morning", "yes"], "lang": "hinglish"},
    {"id": "DIFF_09", "turns": ["kal 12 am"], "lang": "hinglish"},
    {"id": "DIFF_10", "turns": ["kal 12 pm", "yes"], "lang": "hinglish"},
    {"id": "DIFF_11", "turns": ["tomorrow 9 am or 6 pm"], "lang": "en"},
    {"id": "DIFF_12", "turns": ["shaam nahi"], "lang": "hinglish"},
    {"id": "DIFF_13", "turns": ["online payment karunga", "yes"], "lang": "hinglish"},
    {"id": "DIFF_14", "turns": ["cancel order return kar do", "confirm"], "lang": "hinglish"},
    {"id": "DIFF_15", "turns": ["42 Hill Road, Bandra, Mumbai 400050", "yes"], "lang": "en"},
    {"id": "DIFF_16", "turns": ["kal shaam", "STOP", "yes"], "lang": "hinglish"},
    {"id": "DIFF_17", "turns": ["talk to human agent", "STOP"], "lang": "en"},
    {"id": "DIFF_18", "turns": ["kal shaam", "not okay"], "lang": "hinglish"},
    {"id": "DIFF_19", "turns": ["kal shaam", "yes if possible"], "lang": "hinglish"},
    {"id": "DIFF_20", "turns": ["Sunday evening", "yes"], "lang": "en"},
]


async def _run_ops_adapter(scen: dict[str, Any]) -> dict[str, Any]:
    eng = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    Base.metadata.create_all(eng)
    db = sessionmaker(bind=eng, autoflush=False, autocommit=False)()
    writes: list[str] = []

    def handler(req: httpx.Request) -> httpx.Response:
        if req.method == "GET" and "/v1/pincodes/" in req.url.path:
            pin = req.url.path.rsplit("/", 1)[-1]
            return httpx.Response(200, json={"pincode": pin, "serviceable": pin not in {"000000", "999999"}, "valid": True, "city": "Mumbai"})
        if req.method == "POST":
            writes.append(req.url.path.rsplit("/", 1)[-1])
            return httpx.Response(200, json={"status": "ok"})
        return httpx.Response(200, json={"awb": "DIFFAWB", "status": "open", "timeline": []})

    ship = Shipment(
        awb="DIFFAWB",
        ndr_id="DIFFNDR",
        tms_api_key_hash="diff_tenant",
        brand="ShopFast",
        reason_code="CUSTOMER_NOT_REACHABLE",
        preferred_language=scen["lang"],
        city="Pune",
        pincode="411021",
        status="open",
        opted_out=False,
    )
    db.add(ship)
    db.flush()
    tms = TmsClient(api_key="diff-key", base_url="https://tms.test", db=db, transport=httpx.MockTransport(handler))
    orch = ConversationOrchestrator(db, tms, now_ist_fn=lambda: FROZEN_NOW)
    conv, _ = orch.start_outreach(ship)
    for txt in scen["turns"]:
        await orch.handle_customer_message(conv, ship, txt)
    ledger_count = db.query(TmsIdempotencyRecord).count()
    res = {
        "state": conv.state,
        "resolved_outcome": conv.resolved_outcome,
        "opted_out": bool(ship.opted_out),
        "assigned_mode": conv.assigned_mode,
        "pending_action": conv.pending_action,
        "date": (conv.pending_payload_json or {}).get("date") if conv.pending_payload_json else (conv.context_json or {}).get("requested_date"),
        "slot": (conv.pending_payload_json or {}).get("slot") if conv.pending_payload_json else (conv.context_json or {}).get("requested_slot"),
        "writes_count": ledger_count,
    }
    db.close()
    eng.dispose()
    return res


def _run_demo_adapter(scen: dict[str, Any]) -> dict[str, Any]:
    store = DemoSessionStore()
    sess = store.create_session()
    sid = sess["session_id"]
    cid = "demo-hinglish-5" if scen["lang"] == "hinglish" else "demo-en-6"
    for txt in scen["turns"]:
        store.handle_customer_message(sid, cid, txt, now_ist_override=FROZEN_NOW)
    snap = store.get_session(sid)
    assert snap is not None
    entry = snap["details"][cid]
    c = entry["conversation"]
    s = entry["shipment"]
    ctx = c.get("context_json") or {}
    return {
        "state": c["state"],
        "resolved_outcome": c["resolved_outcome"],
        "opted_out": bool(s["opted_out"]),
        "assigned_mode": c["assigned_mode"],
        "pending_action": c["pending_action"],
        "date": (c.get("pending_payload_json") or {}).get("date") if c.get("pending_payload_json") else ctx.get("requested_date"),
        "slot": (c.get("pending_payload_json") or {}).get("slot") if c.get("pending_payload_json") else ctx.get("requested_slot"),
        "writes_count": len(entry["idempotency_records"]),
    }


def _run_pure_core(scen: dict[str, Any]) -> dict[str, Any]:
    stage = ConversationStage.AWAITING_REPLY
    ctx = ConversationContextModel(
        conversation_id="pure-1",
        tenant_scope="pure_tenant",
        shipment_identity="PUREAWB",
        preferred_language=scen["lang"],  # type: ignore[arg-type]
    )
    clock = BusinessClock(now_ist=FROZEN_NOW, today_ist=FROZEN_NOW.date())
    policy = BrandPolicySnapshot(brand="ShopFast")
    pin_map = {"400050": {"serviceable": True, "city": "Mumbai"}, "411021": {"serviceable": True, "city": "Pune"}, "000000": {"serviceable": False, "city": ""}}
    writes = 0
    last_agent = ""
    for txt in scen["turns"]:
        interp = None if ctx.ownership == "human" else build_rule_or_kb_interpretation(
            txt, stage=stage, ctx=ctx, clock=clock, shipment_city="Pune", last_agent_text=last_agent
        )
        dec = process_turn(
            stage=stage, context=ctx, event=CustomerEvent(text=txt, shipment_city="Pune"),
            brand_policy=policy, clock=clock, interpretation=interp, pincode_serviceability=pin_map, last_agent_text=last_agent
        )
        stage = dec.next_stage
        ctx = dec.updated_context
        if dec.execution_command is not None:
            writes += 1
            if dec.execution_command.action_type != "opt_out":
                stage = ConversationStage.RESOLVED
                ctx.resolved_outcome = dec.execution_command.action_type
                ctx.last_successful_action = dec.execution_command.action_type
                ctx.last_action_fingerprint = dec.execution_command.payload_fingerprint
        if dec.response_text:
            last_agent = dec.response_text
    pending_payload = ctx.current_proposal.normalized_payload if (ctx.current_proposal and ctx.current_proposal.status == "pending") else {}
    return {
        "state": to_legacy_state(stage, resolved_outcome=ctx.resolved_outcome),
        "resolved_outcome": ctx.resolved_outcome,
        "opted_out": bool(ctx.opted_out),
        "assigned_mode": ctx.ownership,
        "pending_action": ctx.current_proposal.action_type if (ctx.current_proposal and ctx.current_proposal.status == "pending") else (
            "reattempt" if stage in {ConversationStage.AWAITING_SLOT, ConversationStage.AWAITING_DATE} else ("address_update" if stage == ConversationStage.AWAITING_PINCODE else None)
        ),
        "date": pending_payload.get("date") if pending_payload else ctx.requested_date,
        "slot": pending_payload.get("slot") if pending_payload else ctx.requested_slot,
        "writes_count": writes,
    }


def run_differential() -> dict[str, Any]:
    mismatches: list[dict[str, Any]] = []
    comparisons: list[dict[str, Any]] = []
    for sc in _DIFF_SCENARIOS:
        pure_r = _run_pure_core(sc)
        demo_r = _run_demo_adapter(sc)
        ops_r = asyncio.run(_run_ops_adapter(sc))
        same = (pure_r == demo_r == ops_r)
        comparisons.append({"id": sc["id"], "turns": sc["turns"], "match": same, "core": pure_r, "demo": demo_r, "ops": ops_r})
        if not same:
            mismatches.append({"id": sc["id"], "core": pure_r, "demo": demo_r, "ops": ops_r})
    return {
        "total_scenarios": len(_DIFF_SCENARIOS),
        "matched_scenarios": len(_DIFF_SCENARIOS) - len(mismatches),
        "unexpected_mismatch_count": len(mismatches),
        "mismatches": mismatches,
        "comparisons": comparisons,
    }


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--output", type=str, default="")
    args = parser.parse_args()
    res = run_differential()
    if args.output:
        Path(args.output).write_text(json.dumps(res, indent=2), encoding="utf-8")
    print(f"DIFFERENTIAL: {res['matched_scenarios']}/{res['total_scenarios']} matched | mismatches={res['unexpected_mismatch_count']}")
    if res["unexpected_mismatch_count"] > 0:
        sys.exit(1)


if __name__ == "__main__":
    main()
