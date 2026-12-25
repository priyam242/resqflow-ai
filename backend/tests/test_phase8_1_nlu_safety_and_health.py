"""Phase 8.1E, 8.1F, 8.1I & 8.1K NLU Groups A-F, Stale Release, System Health & Metrics Tests."""

from __future__ import annotations

import asyncio
from datetime import datetime, timedelta, timezone
from pathlib import Path
import sys
from zoneinfo import ZoneInfo

from fastapi.testclient import TestClient
import httpx
import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

REPO_ROOT = Path(__file__).resolve().parents[2]
BACKEND_DIR = REPO_ROOT / "backend"
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from app.config import get_settings  # noqa: E402
from app.conversation.domain.events import BrandPolicySnapshot, BusinessClock, CustomerEvent  # noqa: E402
from app.conversation.domain.state import ConversationContextModel, ConversationStage  # noqa: E402
from app.conversation.engine.interpretation import build_rule_or_kb_interpretation  # noqa: E402
from app.conversation.engine.processor import process_turn  # noqa: E402
from app.database import Base, get_db_session  # noqa: E402
from app.main import app  # noqa: E402
from app.models.conversation import Conversation  # noqa: E402
from app.models.shipment import Shipment  # noqa: E402
from app.models.telemetry import IntegrationHealthRecord  # noqa: E402
from app.services.telemetry import build_integrations_health_report  # noqa: E402

IST_TZ = ZoneInfo("Asia/Kolkata")
FROZEN_NOW = datetime(2026, 12, 24, 9, 0, tzinfo=IST_TZ)  # Thursday 24 Dec 2026 09:00 IST


def _eval_turns(turns: list[str], *, lang: str = "hinglish", clock_dt: datetime = FROZEN_NOW, brand_allowed: tuple[str, ...] = ("reattempt", "address_update", "prepaid", "rto")):
    clock = BusinessClock(now_ist=clock_dt, today_ist=clock_dt.date())
    policy = BrandPolicySnapshot(
        brand="TestBrand",
        allow_reattempt="reattempt" in brand_allowed,
        allow_address_update="address_update" in brand_allowed,
        allow_prepaid="prepaid" in brand_allowed,
        allow_rto="rto" in brand_allowed,
    )
    pin_map = {
        "411021": {"serviceable": True, "city": "Pune"},
        "400050": {"serviceable": True, "city": "Mumbai"},
        "000000": {"serviceable": False, "city": ""},
    }
    stage = ConversationStage.AWAITING_REPLY
    ctx = ConversationContextModel(
        conversation_id="p81-u", tenant_scope="t1", shipment_identity="AWB_U", preferred_language=lang  # type: ignore[arg-type]
    )
    writes: list[str] = []
    last_agent = ""
    last_reply = ""
    for txt in turns:
        interp = None if (ctx.ownership == "human" and "stop" not in txt.lower()) else build_rule_or_kb_interpretation(
            txt, stage=stage, ctx=ctx, clock=clock, shipment_city="Pune", last_agent_text=last_agent
        )
        dec = process_turn(
            stage=stage, context=ctx, event=CustomerEvent(text=txt, shipment_city="Pune"),
            brand_policy=policy, clock=clock, interpretation=interp, pincode_serviceability=pin_map, last_agent_text=last_agent,
        )
        stage = dec.next_stage
        ctx = dec.updated_context
        if dec.execution_command is not None:
            writes.append(dec.execution_command.action_type)
            if dec.execution_command.action_type != "opt_out":
                stage = ConversationStage.RESOLVED
                ctx.resolved_outcome = dec.execution_command.action_type
                ctx.last_successful_action = dec.execution_command.action_type
                ctx.last_action_fingerprint = dec.execution_command.payload_fingerprint
        if dec.response_text:
            last_agent = dec.response_text
            last_reply = dec.response_text
    return stage, ctx, writes, last_reply


def test_group_a_b_c_hinglish_corrections_ambiguities_and_sun_distinction() -> None:
    """Verify Groups A, B, and C natural phrasing, spelling variations, corrections, and 'sun' disambiguation."""
    # Group A spellings
    for txt, exp_d, exp_s in [
        ("aaj sam ko 5 baje", "2026-12-24", "evening"),
        ("aaj sham 5 bje", "2026-12-24", "evening"),
        ("aaj shaam ko 5", "2026-12-24", "evening"),
        ("aj sam me", "2026-12-24", "evening"),
        ("kl subh", "2026-12-25", "morning"),
        ("kal savere", "2026-12-25", "morning"),
        ("kal dophr", "2026-12-25", "afternoon"),
        ("parso shaam", "2026-12-26", "evening"),
        ("kal 6 baje evening", "2026-12-25", "evening"),
        ("आज शाम पाँच बजे", "2026-12-24", "evening"),
        ("कल सुबह", "2026-12-25", "morning"),
        ("sun yaar kal shaam ana", "2026-12-25", "evening"),
    ]:
        st, ctx, w, reply = _eval_turns([txt, "yes"])
        assert st == ConversationStage.RESOLVED and w == ["reattempt"], f"Failed Group A on {txt!r}"
        assert ctx.requested_date == exp_d or (ctx.current_proposal and ctx.current_proposal.normalized_payload.get("date") == exp_d)
        assert ctx.requested_slot == exp_s or (ctx.current_proposal and ctx.current_proposal.normalized_payload.get("slot") == exp_s)
        assert "17:" not in reply and "18:" not in reply  # Never promise exact delivery time when TMS uses slots!

    # "abhi ghar pe nhi hu kal ana" -> waits for slot, does not book aaj!
    st_u, ctx_u, w_u, _ = _eval_turns(["abhi ghar pe nhi hu kal ana", "shaam", "yes"])
    assert st_u == ConversationStage.RESOLVED and w_u == ["reattempt"]

    # Group B corrections & "address nahi bas delivery date change karni hai"
    st_addr, ctx_addr, w_addr, _ = _eval_turns(["address nahi bas delivery date change karni hai"])
    assert ctx_addr.current_intent != "address_update" and st_addr != ConversationStage.AWAITING_PINCODE and w_addr == []
    st_corr, ctx_corr, w_corr, _ = _eval_turns(["tomorrow morning", "actually day after tomorrow evening", "yes"], lang="en")
    assert st_corr == ConversationStage.RESOLVED and ctx_corr.current_proposal.normalized_payload == {"date": "2026-12-26", "slot": "evening"}

    # Group C ambiguities & conditional/negated replies MUST yield 0 writes
    for amb in ["5 baje", "kal", "shaam", "haan", "kal ya parso", "9 am or 6 pm", "morning nahi", "thank you", "theek nahi hai"]:
        _, _, w_amb, _ = _eval_turns([amb])
        assert w_amb == [], f"Unexpected write on {amb!r}"

    for neg_or_cond in [["kal shaam", "yes but nahi"], ["kal shaam", "yes if possible"], ["kal shaam", "maybe"]]:
        _, _, w_nc, _ = _eval_turns(neg_or_cond)
        assert w_nc == [], f"Unexpected booking on {neg_or_cond!r}"

    # "sun , shaam" rejects Sunday cleanly with alternative needing fresh confirmation
    st_sun, ctx_sun, w_sun, _ = _eval_turns(["sun , shaam"])
    assert w_sun == [] and st_sun == ConversationStage.AWAITING_CONFIRMATION


def test_group_d_e_f_continuity_brand_restriction_boundaries_and_stale_release() -> None:
    """Verify Groups D/E/F: language lock across 'ok'/'yes', brand limits, year boundary, IST rollover & stale release."""
    # Group D continuity: Tamil -> 'yes' keeps 'ta'
    st_ta, ctx_ta, w_ta, _ = _eval_turns(["நாளை காலை", "ok"], lang="ta")
    assert ctx_ta.preferred_language == "ta" and st_ta == ConversationStage.RESOLVED and w_ta == ["reattempt"]

    # Group E: brand action restriction blocks disallowed RTO cleanly
    st_rto, _, w_rto, _ = _eval_turns(["cancel order", "yes"], brand_allowed=("reattempt", "address_update"))
    assert w_rto == [] and st_rto != ConversationStage.RESOLVED

    # Group F: Dec 31 -> Jan 01 year boundary & IST midnight rollover (23:55 -> 00:05)
    dec31 = datetime(2026, 12, 31, 23, 55, tzinfo=IST_TZ)
    jan01 = datetime(2027, 1, 1, 0, 5, tzinfo=IST_TZ)
    st_dec, ctx_dec, w_dec, _ = _eval_turns(["tomorrow evening", "yes"], lang="en", clock_dt=dec31)
    assert ctx_dec.current_proposal.normalized_payload == {"date": "2027-01-01", "slot": "evening"} and w_dec == ["reattempt"]
    _, ctx_jan, w_jan, _ = _eval_turns(["today morning", "yes"], lang="en", clock_dt=jan01)
    assert ctx_jan.current_proposal.normalized_payload == {"date": "2027-01-01", "slot": "morning"} and w_jan == ["reattempt"]

    # Stale proposal CANNOT be revived on human release!
    eng = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    Base.metadata.create_all(eng)
    sf = sessionmaker(bind=eng, autoflush=False, autocommit=False)
    def _override_db():
        s = sf()
        try:
            yield s
        finally:
            s.close()

    app.dependency_overrides[get_db_session] = _override_db
    try:
        db = sf()
        sh = Shipment(awb="AWB_REL_STALE", ndr_id="NDR_REL", tms_api_key_hash="t_rel", status="open")
        db.add(sh)
        db.flush()
        expired_iso = (datetime.now(timezone.utc) - timedelta(hours=2)).isoformat()
        cv = Conversation(
            shipment_id=sh.id, awb="AWB_REL_STALE", tms_api_key_hash="t_rel", language="en",
            state="human_active", assigned_mode="human", pending_action="reattempt",
            pending_payload_json={"date": "2026-12-25", "slot": "morning"},
            context_json={
                "ownership": "human",
                "current_proposal": {"proposal_id": "p1", "action_type": "reattempt", "expires_at_iso": expired_iso, "status": "pending"},
            },
        )
        db.add(cv)
        db.commit()
        cid = cv.id
        db.close()

        client = TestClient(app)
        import os
        os.environ["OPS_USERNAME"] = "ops-p81-u"
        os.environ["OPS_PASSWORD"] = "StrongPass81!"
        get_settings.cache_clear()
        r = client.post(f"/api/ops/conversations/{cid}/release", auth=("ops-p81-u", "StrongPass81!"))
        assert r.status_code == 200
        assert r.json()["state"] == "awaiting_reply"
    finally:
        app.dependency_overrides.clear()
        eng.dispose()


def test_section_10_12_system_health_and_honest_metrics() -> None:
    """Verify non-guaranteed cron schedule text, legacy timestamp distinction, and zero-denominator metrics."""
    eng = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    Base.metadata.create_all(eng)
    sf = sessionmaker(bind=eng, autoflush=False, autocommit=False)
    db = sf()
    now_utc = datetime.now(timezone.utc)
    # 6 historical Gemini invocations on a conversation, ZERO IntegrationHealthRecord rows
    sh = Shipment(awb="AWB_TH", ndr_id="NDR_TH", tms_api_key_hash="th", status="open")
    db.add(sh)
    db.flush()
    db.add(Conversation(shipment_id=sh.id, awb="AWB_TH", tms_api_key_hash="th", language="en", llm_calls_count=6, state="awaiting_reply"))
    db.add(IntegrationHealthRecord(subsystem="scheduler", last_status="healthy", last_attempt_at=now_utc, last_success_at=now_utc, last_trigger_source="github_actions_manual"))
    db.commit()

    settings = get_settings()
    rep = build_integrations_health_report(db, settings=settings, gemini_info={"configured": True, "model": "gemini-2.5-flash", "source": "default"}, db_dialect="sqlite")
    assert rep["gemini"]["status"] == "historical_timestamp_unavailable"
    assert rep["gemini"]["last_success_at"] is None
    assert rep["scheduler"]["status"] == "manual_only_schedule_unverified"
    assert rep["scheduler"]["automatic_schedule_verified"] is False
    if settings.MAINTENANCE_TRIGGER_TOKEN.strip():
        assert "not guaranteed" in rep["scheduler"]["configured_schedule"].lower()
    db.close()
    eng.dispose()


def test_phase8_2_contrast_pata_old_address_human_tarikh_and_rto_confirmations() -> None:
    """Verify Phase 8.2 NLU repairs: EN slot contrast, Hindi pata nahi, keep old addr, Dec 26/tarikh & Hindi RTO."""
    # English multi-slot contrast must book evening/afternoon, NEVER morning
    st1, ctx1, wr1, _ = _eval_turns(["Morning tomorrow was wrong, make it evening", "Yes"], lang="en")
    assert st1 == ConversationStage.RESOLVED and wr1 == ["reattempt"]
    assert ctx1.requested_slot == "evening" and ctx1.requested_date == "2026-12-25"

    st2, ctx2, wr2, _ = _eval_turns(["Actually cancel morning and try Saturday afternoon", "Yes"], lang="en")
    assert st2 == ConversationStage.RESOLVED and wr2 == ["reattempt"]
    assert ctx2.requested_slot == "afternoon" and ctx2.requested_date == "2026-12-26"

    # Ambiguous morning or evening stays clarify
    st_amb, _, wr_amb, _ = _eval_turns(["Tomorrow morning or evening"], lang="en")
    assert st_amb == ConversationStage.AWAITING_REPLY and wr_amb == []

    # Devanagari 'पता नहीं' must clarify, never jump to awaiting_pincode
    st_pata, _, wr_pata, _ = _eval_turns(["कल सुबह या शाम कुछ पता नहीं"], lang="hi")
    assert st_pata == ConversationStage.AWAITING_REPLY and wr_pata == []

    # Keep old address exits address_update cleanly
    st_old, ctx_old, wr_old, _ = _eval_turns(["address change karna hai", "purana address hi rehne do"])
    assert st_old == ConversationStage.AWAITING_REPLY and wr_old == []
    assert ctx_old.current_proposal is None

    # 'haan lekin 6 baje' transitions to awaiting_slot while keeping 'kal' (2026-12-25)
    st_6b, ctx_6b, wr_6b, _ = _eval_turns(["kal morning", "haan lekin 6 baje", "evening", "yes"])
    assert st_6b == ConversationStage.RESOLVED and wr_6b == ["reattempt"]
    assert ctx_6b.requested_slot == "evening" and ctx_6b.requested_date == "2026-12-25"

    # Month-first Dec 26 & 26 tarikh & typos
    st_d1, ctx_d1, wr_d1, _ = _eval_turns(["Please try Dec 26 afternoon", "Confirmed"], lang="en")
    assert st_d1 == ConversationStage.RESOLVED and ctx_d1.requested_date == "2026-12-26" and ctx_d1.requested_slot == "afternoon" and wr_d1 == ["reattempt"]

    st_d2, ctx_d2, wr_d2, _ = _eval_turns(["kal aftrnon 1 bje bhejna", "haan kr do"])
    assert st_d2 == ConversationStage.RESOLVED and ctx_d2.requested_date == "2026-12-25" and ctx_d2.requested_slot == "afternoon" and wr_d2 == ["reattempt"]

    # Hindi UPI prepaid, Hindi RTO + 'हाँ कैंसल', and human escalation triggers
    st_upi, ctx_upi, wr_upi, _ = _eval_turns(["यूपीआई से भुगतान करूंगा", "जी हाँ"], lang="hi")
    assert st_upi == ConversationStage.RESOLVED and wr_upi == ["prepaid"]

    st_rto, ctx_rto, wr_rto, _ = _eval_turns(["यह पार्सल कैंसल कर दो वापस ले जाओ", "हाँ कैंसल"], lang="hi")
    assert st_rto == ConversationStage.RESOLVED and wr_rto == ["rto"]

    st_hum, ctx_hum, wr_hum, _ = _eval_turns(["mujhe kisi insaan se baat karni hai"])
    assert st_hum == ConversationStage.HUMAN_ACTIVE and ctx_hum.ownership == "human" and wr_hum == []
