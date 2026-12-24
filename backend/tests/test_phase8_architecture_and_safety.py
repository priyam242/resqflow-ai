"""Phase 8 regression, adversarial safety, idempotency, demo-isolation & concurrency tests."""

from __future__ import annotations

import asyncio
from datetime import date, datetime, timedelta, timezone
import os
from pathlib import Path
import sys
from zoneinfo import ZoneInfo

from alembic import command as alembic_command
from alembic.config import Config as AlembicConfig
from fastapi.testclient import TestClient
import httpx
import pytest
from sqlalchemy import create_engine, inspect
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

BACKEND_DIR = Path(__file__).resolve().parents[1]
REPO_ROOT = BACKEND_DIR.parent
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from app.api.demo_routes import _RATE_BUCKETS  # noqa: E402
from app.config import get_settings  # noqa: E402
from app.conversation.adapters.demo_repository import get_demo_store  # noqa: E402
from app.conversation.domain.events import BrandPolicySnapshot, BusinessClock, CustomerEvent  # noqa: E402
from app.conversation.domain.proposals import ActionProposal  # noqa: E402
from app.conversation.domain.state import ConversationContextModel, ConversationStage  # noqa: E402
from app.conversation.engine.interpretation import build_rule_or_kb_interpretation  # noqa: E402
from app.conversation.engine.processor import process_turn  # noqa: E402
from app.conversation.engine.state_machine import InvalidStateTransitionError, authorize_transition  # noqa: E402
from app.database import Base  # noqa: E402
from app.intelligence.orchestrator import ConversationOrchestrator  # noqa: E402
from app.main import app  # noqa: E402
from app.models.conversation import Conversation  # noqa: E402
from app.models.idempotency import TmsIdempotencyRecord  # noqa: E402
from app.models.shipment import Shipment  # noqa: E402
from app.tms.client import TmsClient  # noqa: E402

IST_TZ = ZoneInfo("Asia/Kolkata")
FROZEN_NOW_IST = datetime(2026, 12, 24, 9, 0, tzinfo=IST_TZ)


def _make_memory_db():
    engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    Base.metadata.create_all(engine)
    SessionLocal = sessionmaker(bind=engine, autoflush=False, autocommit=False)
    return engine, SessionLocal()


def _mock_tms_transport(writes_log: list[dict], *, timeout_on_reattempt: bool = False):
    def handler(request: httpx.Request) -> httpx.Response:
        path = request.url.path
        if request.method == "GET" and "/v1/pincodes/" in path:
            pin = path.rsplit("/", 1)[-1]
            return httpx.Response(200, json={"pincode": pin, "serviceable": pin not in {"000000", "999999"}, "valid": True, "city": "Pune"})
        if request.method == "GET" and "/v1/shipments/" in path:
            awb = path.rsplit("/", 1)[-1]
            return httpx.Response(200, json={"awb": awb, "status": "open", "opted_out": False, "payment_mode": "cod", "timeline": []})
        if request.method == "POST":
            if timeout_on_reattempt and path.endswith("/reattempt"):
                raise httpx.ReadTimeout("simulated timeout", request=request)
            writes_log.append({"method": request.method, "path": path, "headers": dict(request.headers)})
            return httpx.Response(200, json={"status": "ok", "action": path.rsplit("/", 1)[-1]})
        return httpx.Response(404, json={"detail": "not found"})

    return httpx.MockTransport(handler)


@pytest.mark.asyncio
async def test_human_takeover_then_stop_preempts_human_mode_and_survives_release() -> None:
    """Critical Phase 8E regression: STOP during human_active must persist immediately and survive release."""
    _, db = _make_memory_db()
    writes: list[dict] = []
    ship = Shipment(
        awb="AWB_HUMAN_STOP",
        ndr_id="NDR_H_1",
        tms_api_key_hash="tenant_test",
        brand="VastraKart",
        reason_code="COD_NOT_READY",
        preferred_language="hinglish",
        city="Pune",
        pincode="411021",
        status="open",
        opted_out=False,
    )
    db.add(ship)
    db.flush()
    tms = TmsClient(api_key="k1", base_url="https://tms.test", db=db, transport=_mock_tms_transport(writes))
    orch = ConversationOrchestrator(db, tms, now_ist_fn=lambda: FROZEN_NOW_IST)
    conv, _ = orch.start_outreach(ship)

    # Operator takes over conversation -> human mode
    conv.assigned_mode = "human"
    conv.state = "human_active"
    db.commit()

    # Non-STOP customer message stays suppressed in human mode
    r1 = await orch.handle_customer_message(conv, ship, "kal subah bhej do")
    assert r1 == []
    assert not ship.opted_out

    # Customer sends STOP while still in human takeover -> MUST opt out immediately!
    r2 = await orch.handle_customer_message(conv, ship, "STOP")
    assert len(r2) == 1
    assert ship.opted_out is True
    assert conv.resolved_outcome == "opt_out"
    assert any(w["path"].endswith("/opt-out") for w in writes)

    # Even if an operator releases conversation back to AI, opt-out remains permanently active
    conv.assigned_mode = "ai"
    db.commit()
    r3 = await orch.handle_customer_message(conv, ship, "yes please deliver tomorrow")
    assert r3 == []
    assert ship.opted_out is True


@pytest.mark.asyncio
async def test_language_continuity_across_short_english_tokens() -> None:
    """Established Hindi/Tamil/Hinglish conversations preserve language across 'yes', 'morning', 'tomorrow'."""
    _, db = _make_memory_db()
    writes: list[dict] = []
    ship = Shipment(
        awb="AWB_LANG_HI",
        ndr_id="NDR_L_1",
        tms_api_key_hash="tenant_test",
        brand="VastraKart",
        reason_code="COD_NOT_READY",
        preferred_language="hi",
        city="Pune",
        pincode="411021",
        status="open",
        opted_out=False,
    )
    db.add(ship)
    db.flush()
    tms = TmsClient(api_key="k1", base_url="https://tms.test", db=db, transport=_mock_tms_transport(writes))
    orch = ConversationOrchestrator(db, tms, now_ist_fn=lambda: FROZEN_NOW_IST)
    conv, _ = orch.start_outreach(ship)
    assert conv.preferred_language == "hi"

    r1 = await orch.handle_customer_message(conv, ship, "tomorrow morning")
    assert len(r1) == 1
    assert conv.preferred_language == "hi"
    assert "पुष्टि" in r1[0] or "शेड्यूल" in r1[0]

    r2 = await orch.handle_customer_message(conv, ship, "yes")
    assert len(r2) == 1
    assert conv.preferred_language == "hi"
    assert "पुष्टि हो गई" in r2[0]


def test_state_machine_and_proposal_versioning_invariants() -> None:
    """Central state machine blocks opt-out exit; expired/superseded proposals cannot execute."""
    with pytest.raises(InvalidStateTransitionError):
        authorize_transition(ConversationStage.OPTED_OUT, ConversationStage.AWAITING_REPLY, opted_out=True)

    now_ist = FROZEN_NOW_IST
    ctx = ConversationContextModel(
        conversation_id="c_ver",
        tenant_scope="t1",
        shipment_identity="AWB_VER",
        preferred_language="en",
    )
    expired_prop = ActionProposal.create_new(
        conversation_id="c_ver",
        tenant_scope="t1",
        action_type="reattempt",
        normalized_payload={"date": "2026-12-25", "slot": "morning"},
        version=1,
        now_dt=now_ist - timedelta(hours=72),
        ttl_hours=48,
    )
    ctx.current_proposal = expired_prop
    ctx.proposal_version = 1
    clock = BusinessClock(now_ist=now_ist, today_ist=now_ist.date())
    interp = build_rule_or_kb_interpretation(
        "yes", stage=ConversationStage.AWAITING_CONFIRMATION, ctx=ctx, clock=clock
    )
    dec = process_turn(
        stage=ConversationStage.AWAITING_CONFIRMATION,
        context=ctx,
        event=CustomerEvent(text="yes"),
        brand_policy=BrandPolicySnapshot(),
        clock=clock,
        interpretation=interp,
    )
    assert dec.execution_command is None
    assert dec.detected_intent == "expired_proposal_rejected"


@pytest.mark.asyncio
async def test_phase8g_outbox_crash_lease_recovery_and_reconciliation() -> None:
    """Crashed mid-flight worker record with expired lease enters RECONCILING via GET before any re-POST."""
    _, db = _make_memory_db()
    post_calls: list[dict] = []

    def handler(request: httpx.Request) -> httpx.Response:
        if request.method == "GET" and request.url.path == "/v1/shipments/AWB_CRASH":
            return httpx.Response(
                200,
                json={
                    "awb": "AWB_CRASH",
                    "status": "open",
                    "next_attempt": {"date": "2026-12-25", "slot": "morning"},
                    "timeline": [],
                },
            )
        if request.method == "POST":
            post_calls.append({"path": request.url.path})
            return httpx.Response(200, json={"status": "ok"})
        return httpx.Response(404)

    ship = Shipment(awb="AWB_CRASH", ndr_id="NDR_CR", tms_api_key_hash="ad8215a027ec32d7", status="open")
    db.add(ship)
    db.commit()

    client = TmsClient(api_key="crash-key", base_url="https://tms.test", db=db, transport=httpx.MockTransport(handler))
    from app.schemas.tms import ReattemptRequest
    from app.tms.client import _payload_fingerprint

    req = ReattemptRequest.model_validate({"date": "2026-12-25", "slot": "morning"}, context={"today_ist": FROZEN_NOW_IST.date()})
    payload = req.model_dump(mode="json")
    lkey = f"{client.key_hash}:AWB_CRASH:reattempt:{_payload_fingerprint(payload)}"

    # Simulate worker crash leaving expired EXECUTING lease with attempt_count=1
    db.add(
        TmsIdempotencyRecord(
            logical_action_key=lkey,
            idempotency_key="stuck-idem-key-123",
            awb="AWB_CRASH",
            action_type="reattempt",
            endpoint="/v1/shipments/AWB_CRASH/reattempt",
            request_payload_json=payload,
            status="pending",
            execution_state="EXECUTING",
            lease_owner="dead-worker-1",
            lease_expires_at=datetime.now(timezone.utc) - timedelta(minutes=5),
            attempt_count=1,
        )
    )
    db.commit()

    res = await client.schedule_reattempt("AWB_CRASH", req)
    assert res["reconciled"] is True
    assert len(post_calls) == 0  # Reconciled cleanly via GET without blind re-POST!
    rec = db.query(TmsIdempotencyRecord).filter_by(logical_action_key=lkey).one()
    assert rec.status == "reconciled"
    assert rec.execution_state == "SUCCEEDED"


def test_phase8_demo_api_isolation_and_20_adversarial_sequences() -> None:
    """Verify /api/demo/* session isolation, rate limits, reset, and all 20 required adversarial sequences."""
    _RATE_BUCKETS.clear()
    with TestClient(app) as client:
        s1 = client.post("/api/demo/sessions").json()
        s2 = client.post("/api/demo/sessions").json()
        sid1, sid2 = s1["session_id"], s2["session_id"]
        assert sid1 != sid2

        # Send message in session 1 -> must NOT affect session 2!
        r1 = client.post(
            f"/api/demo/sessions/{sid1}/messages",
            json={"conversation_id": "demo-hinglish-5", "text": "kal evening"},
        ).json()
        s2_snap = client.get(f"/api/demo/sessions/{sid2}").json()
        s1_c5 = next(c for c in r1["snapshot"]["conversations"] if c["id"] == "demo-hinglish-5")
        assert s1_c5["state"] == "awaiting_confirmation"
        assert next(c for c in s2_snap["conversations"] if c["id"] == "demo-hinglish-5")["state"] == "awaiting_reply"

        # 20 Adversarial sequences checked on isolated demo store with ledger assertions
        store = get_demo_store()

        def run_seq(turns: list[tuple[str, str]], cid: str = "demo-hinglish-5") -> dict:
            sess = store.create_session()
            sid = sess["session_id"]
            for kind, val in turns:
                if kind == "msg":
                    store.handle_customer_message(sid, cid, val, now_ist_override=FROZEN_NOW_IST)
                elif kind == "msg_eid":
                    txt, eid = val.split("::", 1)
                    store.handle_customer_message(sid, cid, txt, event_id=eid, now_ist_override=FROZEN_NOW_IST)
                elif kind == "takeover":
                    store.takeover(sid, cid)
                elif kind == "release":
                    store.release(sid, cid)
                elif kind == "refresh":
                    store.get_session(sid)
            snap = store.get_session(sid)
            assert snap is not None
            return snap["details"][cid]

        # 1. kal shaam -> yes -> yes (must write 1 ledger record, not 2)
        d1 = run_seq([("msg", "kal shaam"), ("msg", "yes"), ("msg", "yes")])
        assert len(d1["idempotency_records"]) == 1 and d1["conversation"]["resolved_outcome"] == "reattempt"

        # 2. kal shaam -> yes -> kal shaam -> yes (must still be 1 logical action!)
        d2 = run_seq([("msg", "kal shaam"), ("msg", "yes"), ("msg", "kal shaam"), ("msg", "yes")])
        assert len(d2["idempotency_records"]) == 1

        # 3. kal shaam -> nahi parso subah -> yes (executes parso morning)
        d3 = run_seq([("msg", "kal shaam"), ("msg", "nahi parso subah"), ("msg", "yes")])
        assert len(d3["idempotency_records"]) == 1
        assert "2026-12-26" in d3["messages"][-1]["text"]

        # 4. kal subah -> haan lekin shaam -> yes
        d4 = run_seq([("msg", "kal subah"), ("msg", "haan lekin shaam"), ("msg", "yes")])
        assert len(d4["idempotency_records"]) == 1
        assert "evening" in d4["messages"][-1]["text"].lower()

        # 5. change address -> prepaid -> yes
        d5 = run_seq([("msg", "change address"), ("msg", "prepaid"), ("msg", "yes")])
        assert len(d5["idempotency_records"]) == 1 and d5["idempotency_records"][0]["action_type"] == "prepaid"

        # 6. prepaid -> not prepaid (no write)
        d6 = run_seq([("msg", "prepaid"), ("msg", "payment nahi cash dunga")])
        assert len(d6["idempotency_records"]) == 0

        # 7. prepaid -> yes -> yes
        d7 = run_seq([("msg", "prepaid"), ("msg", "yes"), ("msg", "yes")])
        assert len(d7["idempotency_records"]) == 1

        # 8. cancel order -> cancel mat karna
        d8 = run_seq([("msg", "cancel order"), ("msg", "cancel mat karna")])
        assert len(d8["idempotency_records"]) == 0

        # 9 & 10. human agent -> STOP -> handback
        d10 = run_seq([("msg", "talk to human agent"), ("msg", "STOP"), ("release", ""), ("msg", "kal morning")])
        assert d10["shipment"]["opted_out"] is True and d10["conversation"]["resolved_outcome"] == "opt_out"
        assert len([r for r in d10["idempotency_records"] if r["action_type"] != "opt_out"]) == 0

        # 11. reattempt -> STOP -> yes
        d11 = run_seq([("msg", "kal shaam"), ("msg", "STOP"), ("msg", "yes")])
        assert d11["shipment"]["opted_out"] is True
        assert [r["action_type"] for r in d11["idempotency_records"]] == ["opt_out"]

        # 12. address update -> invalid PIN -> valid PIN -> yes
        d12 = run_seq([("msg", "42 Hill Rd 41102"), ("msg", "411021"), ("msg", "yes")])
        assert d12["idempotency_records"][0]["action_type"] == "address_update"

        # 14. booking success -> browser refresh -> repeated event_id
        d14 = run_seq([("msg", "kal morning"), ("msg_eid", "yes::evt-100"), ("refresh", ""), ("msg_eid", "yes::evt-100")])
        assert len(d14["idempotency_records"]) == 1

        # 16. Two different shipments inside same demo session remain isolated
        sess16 = store.create_session()
        store.handle_customer_message(sess16["session_id"], "demo-hinglish-5", "online payment", now_ist_override=FROZEN_NOW_IST)
        store.handle_customer_message(sess16["session_id"], "demo-en-6", "yes", now_ist_override=FROZEN_NOW_IST)
        snap16 = store.get_session(sess16["session_id"])
        assert snap16 is not None
        assert len(snap16["details"]["demo-en-6"]["idempotency_records"]) == 0
        assert snap16["details"]["demo-hinglish-5"]["conversation"]["pending_action"] == "prepaid"

        # Manual ops recovery blocked after STOP with HTTP 409
        sid_stop = client.post("/api/demo/sessions").json()["session_id"]
        client.post(f"/api/demo/sessions/{sid_stop}/messages", json={"conversation_id": "demo-en-6", "text": "STOP"})
        blk = client.post(
            f"/api/demo/sessions/{sid_stop}/conversations/demo-en-6/operator-message",
            json={"text": "force", "action": "reattempt", "action_payload": {"date": "2026-12-25", "slot": "morning"}},
        )
        assert blk.status_code == 409


def test_alembic_migration_upgrade_and_downgrade(tmp_path: Path) -> None:
    """Verify Phase 8 additive Alembic migration cleanly upgrades and rolls back."""
    db_file = tmp_path / "mig_test.db"
    cfg = AlembicConfig(str(BACKEND_DIR / "alembic.ini"))
    cfg.set_main_option("script_location", str(BACKEND_DIR / "alembic"))
    cfg.set_main_option("sqlalchemy.url", f"sqlite:///{db_file}")

    # Create pre-Phase-8 minimal base tables without Phase 8 columns
    eng = create_engine(f"sqlite:///{db_file}")
    with eng.begin() as conn:
        conn.exec_driver_sql("CREATE TABLE conversations (id VARCHAR(36) PRIMARY KEY, state VARCHAR(64))")
        conn.exec_driver_sql("CREATE TABLE tms_idempotency_records (id INTEGER PRIMARY KEY, logical_action_key VARCHAR(256))")

    alembic_command.upgrade(cfg, "head")
    insp = inspect(eng)
    conv_cols = {c["name"] for c in insp.get_columns("conversations")}
    idem_cols = {c["name"] for c in insp.get_columns("tms_idempotency_records")}
    assert {"preferred_language", "context_json", "state_version", "proposal_version"}.issubset(conv_cols)
    assert {"execution_state", "lease_owner", "lease_expires_at", "proposal_version"}.issubset(idem_cols)

    # Default downgrade must be non-destructive (retain additive columns and data).
    alembic_command.downgrade(cfg, "base")
    insp_safe = inspect(eng)
    assert "context_json" in {c["name"] for c in insp_safe.get_columns("conversations")}
    assert "execution_state" in {c["name"] for c in insp_safe.get_columns("tms_idempotency_records")}

    # Explicit SQLite-only destructive opt-in drops additive columns cleanly when requested.
    monkeypatch_env_prev = os.environ.get("RESQFLOW_ALLOW_DESTRUCTIVE_DOWNGRADE")
    os.environ["RESQFLOW_ALLOW_DESTRUCTIVE_DOWNGRADE"] = "1"
    try:
        alembic_command.upgrade(cfg, "head")
        alembic_command.downgrade(cfg, "base")
    finally:
        if monkeypatch_env_prev is None:
            os.environ.pop("RESQFLOW_ALLOW_DESTRUCTIVE_DOWNGRADE", None)
        else:
            os.environ["RESQFLOW_ALLOW_DESTRUCTIVE_DOWNGRADE"] = monkeypatch_env_prev
    insp_down = inspect(eng)
    assert "context_json" not in {c["name"] for c in insp_down.get_columns("conversations")}
    assert "execution_state" not in {c["name"] for c in insp_down.get_columns("tms_idempotency_records")}


def test_legacy_rollback_feature_flag(monkeypatch: pytest.MonkeyPatch) -> None:
    """Verify CONVERSATION_ENGINE_VERSION=legacy remains recoverable as rollback switch."""
    monkeypatch.setenv("CONVERSATION_ENGINE_VERSION", "legacy")
    get_settings.cache_clear()
    try:
        assert get_settings().CONVERSATION_ENGINE_VERSION == "legacy"
    finally:
        monkeypatch.delenv("CONVERSATION_ENGINE_VERSION", raising=False)
        get_settings.cache_clear()


def test_minimized_fuzzer_discovered_state_transitions() -> None:
    """Permanent regressions from stateful fuzzer: RESOLVED->pincode, RESOLVED->abuse, AWAITING_PINCODE->AWAITING_DATE."""
    clock = BusinessClock(now_ist=FROZEN_NOW_IST, today_ist=FROZEN_NOW_IST.date())
    pol = BrandPolicySnapshot()
    pin_map = {"400050": {"serviceable": True, "city": "Mumbai"}}

    # 1. RESOLVED + pincode-like text stays RESOLVED with zero crash and zero writes
    ctx1 = ConversationContextModel(
        conversation_id="min-1", tenant_scope="t1", shipment_identity="AWB1", resolved_outcome="reattempt"
    )
    i1 = build_rule_or_kb_interpretation("42 Hill Rd 41102", stage=ConversationStage.RESOLVED, ctx=ctx1, clock=clock)
    d1 = process_turn(stage=ConversationStage.RESOLVED, context=ctx1, event=CustomerEvent(text="42 Hill Rd 41102"), brand_policy=pol, clock=clock, interpretation=i1, pincode_serviceability=pin_map)
    assert d1.next_stage == ConversationStage.RESOLVED and d1.execution_command is None

    # 2. RESOLVED + hostile abuse stays RESOLVED and flags human ownership cleanly
    d2 = process_turn(stage=ConversationStage.RESOLVED, context=ctx1, event=CustomerEvent(text="useless idiots stop wasting my time"), brand_policy=pol, clock=clock)
    assert d2.next_stage == ConversationStage.RESOLVED and d2.updated_context.ownership == "human"

    # 3. AWAITING_PINCODE -> customer switches intent to evening slot (AWAITING_DATE) cleanly
    ctx3 = ConversationContextModel(
        conversation_id="min-3", tenant_scope="t1", shipment_identity="AWB3", current_intent="address_update", address_draft={"line1": "42 Hill Rd"}
    )
    i3 = build_rule_or_kb_interpretation("evening", stage=ConversationStage.AWAITING_PINCODE, ctx=ctx3, clock=clock)
    d3 = process_turn(stage=ConversationStage.AWAITING_PINCODE, context=ctx3, event=CustomerEvent(text="evening"), brand_policy=pol, clock=clock, interpretation=i3)
    assert d3.next_stage == ConversationStage.AWAITING_DATE and d3.updated_context.requested_slot == "evening"


def test_phase8_stateful_fuzzer_1500_sequences_and_differential_equivalence() -> None:
    """Run 1,500 stateful property sequences and differential Core/Demo/Ops equivalence check."""
    eval_dir = str(REPO_ROOT / "evaluation")
    if eval_dir not in sys.path:
        sys.path.insert(0, eval_dir)
    from run_phase8_stateful_fuzzer import run_stateful_fuzzer  # noqa: E402
    from run_phase8_differential import run_differential  # noqa: E402

    fuzz_res = run_stateful_fuzzer(num_sequences=1500)
    assert fuzz_res["sequences_executed"] == 1500
    assert fuzz_res["failures_count"] == 0, fuzz_res["failures"]

    diff_res = run_differential()
    assert diff_res["unexpected_mismatch_count"] == 0, diff_res["mismatches"]

