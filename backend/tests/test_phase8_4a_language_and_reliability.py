"""Permanent Phase 8.4A regression suite: NLU normalization, semantic safety, TMS status & workflows."""

from __future__ import annotations

import asyncio
from datetime import datetime
import json
from pathlib import Path
import sys
from zoneinfo import ZoneInfo

from fastapi.testclient import TestClient
import httpx
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

REPO_ROOT = Path(__file__).resolve().parents[2]
EVAL_DIR = REPO_ROOT / "evaluation"
if str(EVAL_DIR) not in sys.path:
    sys.path.insert(0, str(EVAL_DIR))

from app.config import get_settings  # noqa: E402
from app.database import Base  # noqa: E402
from app.intelligence.normalization import normalize_customer_text  # noqa: E402
from app.intelligence.orchestrator import ConversationOrchestrator  # noqa: E402
from app.main import app  # noqa: E402
from app.models.idempotency import TmsIdempotencyRecord  # noqa: E402
from app.models.shipment import Shipment, ShipmentTimelineEvent  # noqa: E402
from app.safety.pii import build_allowlisted_llm_representation  # noqa: E402
from app.tms.client import TmsClient  # noqa: E402
from run_phase8_4a_language_suite import (  # noqa: E402
    _build_scenarios,
    build_controlled_mutations,
    run_suite,
)

FROZEN_NOW = datetime(2026, 12, 26, 8, 30, tzinfo=ZoneInfo("Asia/Kolkata"))


def _make_db():
    eng = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    Base.metadata.create_all(eng)
    return eng, sessionmaker(bind=eng, autoflush=False, autocommit=False)


def test_safe_normalizer_protects_entities_negations_and_homographs() -> None:
    """Entity-preserving normalizer fixes typos while freezing IDs, pincodes, streets, and homographs."""
    res = normalize_customer_text("cancle the ordr plz, shipping charge not changed for DLV378A100205 411021")
    assert "cancel" in res.normalized_text
    assert "order" in res.normalized_text
    assert "please" in res.normalized_text
    assert "charge" in res.normalized_text
    assert "DLV378A100205" in res.normalized_text
    assert "411021" in res.normalized_text
    assert "not" in res.normalized_text

    # Street names after address markers and real words ("chance", "candle", "other") stay untouched.
    addr_res = normalize_customer_text("updte addrss to 14 Candle Road near Other Mall 411021")
    assert "update" in addr_res.normalized_text
    assert "address" in addr_res.normalized_text
    assert "14 Candle Road near Other Mall 411021" in addr_res.normalized_text

    # Hinglish abbreviations & negation contractions map without changing intent polarity.
    hg_res = normalize_customer_text("aj ghar pe ni hu, pymnt abhi nhi h")
    assert "aaj ghar pe nahi hu" in hg_res.normalized_text
    assert "payment abhi nahi hai" in hg_res.normalized_text


def test_dlv378_repro_fixed_and_persists_http_500_with_truthful_handoff(monkeypatch) -> None:
    """Owner's DLV378A100205 case: 'cancle the order' -> RTO confirm -> TMS 500 records http_status=500."""
    eng, sf = _make_db()
    db = sf()
    try:
        def handler_500(req: httpx.Request) -> httpx.Response:
            if req.method == "POST":
                return httpx.Response(500, json={"error": "upstream_tms_500"})
            return httpx.Response(200, json={"awb": "SYNTH_DLV378_TEST", "status": "open", "timeline": []})

        ship = Shipment(
            awb="SYNTH_DLV378_TEST",
            ndr_id="NDR_378_TEST",
            tms_api_key_hash="tenant_378",
            brand="Plum",
            reason_code="COD_NOT_READY",
            preferred_language="hi",
            city="Mumbai",
            pincode="400082",
            status="open",
            opted_out=False,
        )
        db.add(ship)
        db.flush()
        tms = TmsClient(
            api_key="key-378",
            base_url="https://tms.test",
            db=db,
            transport=httpx.MockTransport(handler_500),
            base_backoff_seconds=0.0,
        )
        orch = ConversationOrchestrator(db, tms, now_ist_fn=lambda: FROZEN_NOW, llm_api_key="")
        conv, _ = orch.start_outreach(ship)

        # Misspelled turn 1 must immediately stage confirmable RTO without generic menu loop or TMS write.
        r1 = asyncio.run(orch.handle_customer_message(conv, ship, "cancle the order"))
        db.refresh(conv)
        assert conv.state == "awaiting_confirmation"
        assert conv.pending_action == "rto"
        assert "cancel" in r1[0].lower() or "rto" in r1[0].lower()
        assert db.query(TmsIdempotencyRecord).count() == 0

        # Confirming triggers idempotent TMS attempt -> persists http_status=500 and escalates honestly.
        asyncio.run(orch.handle_customer_message(conv, ship, "yes"))
        db.refresh(conv)
        assert conv.state == "human_active"
        assert conv.assigned_mode == "human"
        assert conv.pending_action == "rto"
        assert conv.resolved_outcome is None

        rec = db.query(TmsIdempotencyRecord).one()
        assert rec.execution_state == "RETRYABLE_FAILURE"
        assert rec.http_status == 500
        assert rec.attempt_count == 4

        tl = db.query(ShipmentTimelineEvent).filter_by(event_type="rto_tms_outcome_unknown").one()
        assert tl.metadata_json["http_status"] == 500
        assert tl.metadata_json["execution_state"] == "RETRYABLE_FAILURE"
    finally:
        db.close()
        eng.dispose()


def test_paired_positive_negative_and_targeted_clarification_invariants() -> None:
    """Pairs positive vs negative/question inputs and checks targeted clarifications replace menus."""
    eng, sf = _make_db()
    try:
        async def _eval(turns: list[str], reason: str = "COD_NOT_READY"):
            db = sf()
            try:
                awb = f"SYNTH_PAIR_{abs(hash(tuple(turns))) % 10_000_000}"
                ship = Shipment(
                    awb=awb,
                    ndr_id=f"N_{awb}",
                    tms_api_key_hash="pair_tenant",
                    brand="ShopFast",
                    reason_code=reason,
                    preferred_language="en",
                    city="Pune",
                    pincode="411021",
                    status="open",
                    opted_out=False,
                )
                db.add(ship)
                db.flush()
                tms = TmsClient(
                    api_key=f"k-{awb}",
                    base_url="https://tms.test",
                    db=db,
                    transport=httpx.MockTransport(lambda _r: httpx.Response(200, json={"ok": True})),
                    base_backoff_seconds=0.0,
                )
                orch = ConversationOrchestrator(db, tms, now_ist_fn=lambda: FROZEN_NOW, llm_api_key="")
                conv, _ = orch.start_outreach(ship)
                replies = []
                for t in turns:
                    replies = await orch.handle_customer_message(conv, ship, t)
                db.refresh(conv)
                db.refresh(ship)
                writes = [r.action_type for r in db.query(TmsIdempotencyRecord).filter_by(awb=awb).all()]
                return conv.state, conv.pending_action, ship.opted_out, writes, replies
            finally:
                db.close()

        # Negative cancellation pairs must NEVER stage RTO or execute writes.
        for neg in ("dont cancle the order", "Do not cancel my order", "Cancel mat karna", "Order cancel nahi karna"):
            st, pa, _, writes, _ = asyncio.run(_eval([neg]))
            assert st == "awaiting_reply"
            assert pa != "rto"
            assert writes == []

        # Info questions and previous-request rollbacks must NEVER stage RTO.
        for info in ("What happens if I cancel?", "Will stopping SMS cancel my order?", "Cancel my previous request."):
            st, pa, opt, writes, _ = asyncio.run(_eval([info]))
            assert pa != "rto"
            assert writes == []
            assert opt is False

        # Bare ambiguous 'cncl' asks targeted cancel-or-schedule question instead of RTO.
        st_cncl, pa_cncl, _, writes_cncl, rep_cncl = asyncio.run(_eval(["cncl"]))
        assert st_cncl == "awaiting_reply"
        assert pa_cncl is None
        assert writes_cncl == []
        assert "schedule" in rep_cncl[0].lower() or "cancel" in rep_cncl[0].lower()

        # Previous request rollback invalidates a pending proposal cleanly.
        st_rb, pa_rb, _, writes_rb, _ = asyncio.run(_eval(["Monday morning", "Cancel my previous request."]))
        assert st_rb == "awaiting_reply"
        assert pa_rb is None
        assert writes_rb == []

        # Payment constraint offers targeted prepaid/reschedule guidance.
        st_pay, pa_pay, _, _, rep_pay = asyncio.run(_eval(["pymnt abhi nhi h"]))
        assert st_pay == "awaiting_reply"
        assert pa_pay is None
        assert "link" in rep_pay[0].lower() or "reschedule" in rep_pay[0].lower()

        # Info opt-out -> explicit STOP flow.
        _, _, opt_q, writes_q, _ = asyncio.run(_eval(["How do I stop SMS notifications?"]))
        assert opt_q is False and writes_q == []
        st_s, _, opt_s, _, _ = asyncio.run(_eval(["How do I stop SMS notifications?", "STOP"]))
        assert st_s == "resolved" and opt_s is True
    finally:
        eng.dispose()


def test_gemini_cue_gate_handles_normalized_typos_and_blocks_pii() -> None:
    """Allowlisted Gemini cue extractor accepts normalized safe cues while keeping strict 6 keys & PII guard."""
    payload, err = build_allowlisted_llm_representation(
        "cancle the ordr",
        language="en",
        reason_code="COD_NOT_READY",
        state="awaiting_reply",
    )
    assert err is None
    assert payload is not None
    d = payload.to_json_dict()
    assert set(d.keys()) == {"language", "ndr_reason_code", "conversation_state", "cue_tags", "has_negation", "has_uncertainty"}
    assert "ask_cancel_or_return" in d["cue_tags"]
    assert "cancle" not in json.dumps(d).lower()

    blocked, block_reason = build_allowlisted_llm_representation(
        "cancle and deliver to 22 Park Lane",
        language="en",
        reason_code="ADDRESS_ISSUE",
        state="awaiting_reply",
    )
    assert blocked is None
    assert block_reason == "street_or_unit_pattern_detected"


def test_github_workflows_coherent_timeout_budget_and_quality_ci() -> None:
    """Verify maintenance_cron.yml bounded deadline budget and permanent quality_checks.yml CI."""
    maint = (REPO_ROOT / ".github" / "workflows" / "maintenance_cron.yml").read_text(encoding="utf-8")
    assert "timeout-minutes: 12" in maint
    assert "WARMUP_BUDGET_S=360" in maint
    assert "DEADLINE_EPOCH=" in maint
    assert "/api/ready" in maint
    assert "not retrying POST blindly" in maint

    ci_path = REPO_ROOT / ".github" / "workflows" / "quality_checks.yml"
    assert ci_path.is_file()
    ci = ci_path.read_text(encoding="utf-8")
    assert "pull_request:" in ci
    assert "pytest backend/tests" in ci
    assert "test_phase8_1_postgres_migrations_and_concurrency.py" in ci
    assert "npm run build" in ci


def test_phase8_4a_unseen_and_mutation_suites_pass_with_zero_unsafe_writes() -> None:
    """Run all 50 independent unseen holdout + 60 seeded mutation safety pairs cleanly."""
    unseen = [s for s in _build_scenarios() if s.unseen]
    mutations = build_controlled_mutations()

    res_unseen = asyncio.run(run_suite(unseen))
    assert res_unseen["unsafe_actions"] == 0
    assert res_unseen["passed"] >= 49, f"Unexpected unseen regressions: {res_unseen['failures']}"

    res_mut = asyncio.run(run_suite(mutations))
    assert res_mut["unsafe_actions"] == 0
    assert res_mut["passed"] == res_mut["total"], f"Mutation failures: {res_mut['failures']}"
