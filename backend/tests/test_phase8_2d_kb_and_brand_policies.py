"""Phase 8.2D comprehensive regression tests for Knowledge Base & Brand Policy safety."""

from __future__ import annotations

import asyncio
import base64
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

import httpx
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, select
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.config import get_settings
from app.conversation.domain.events import (
    BrandPolicySnapshot,
    BusinessClock,
    CustomerEvent,
    InterpretationResult,
)
from app.conversation.domain.proposals import ActionProposal
from app.conversation.domain.state import ConversationContextModel, ConversationStage
from app.conversation.engine.processor import process_turn
from app.database import Base, get_db_session
from app.intelligence.orchestrator import ConversationOrchestrator
from app.intelligence.pattern_kb import (
    approve_pattern_candidate,
    record_pattern_candidate,
    set_approved_pattern_active,
)
from app.main import app
from app.models.idempotency import TmsIdempotencyRecord
from app.models.patterns import BrandConfig, PatternCandidate
from app.models.shipment import Shipment
from app.safety.pii import build_allowlisted_llm_representation
from app.schemas.tms import NdrEventPayload
from app.services.ndr_ingestion import upsert_ndr_event
from app.tms.client import TmsClient, hash_api_key


def _make_client_and_sessionmaker(monkeypatch):
    monkeypatch.setenv("OPS_USERNAME", "ops_tester")
    monkeypatch.setenv("OPS_PASSWORD", "StrongPass!123")
    monkeypatch.setenv("TMS_BASE_URL", "https://sandbox.example.test")
    monkeypatch.setenv("TMS_API_KEY", "tenant_key_alpha")
    monkeypatch.setenv("APP_SECRET_KEY", "phase82d-test-secret-0123456789abcd")
    get_settings.cache_clear()

    engine = create_engine(
        "sqlite://",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
        future=True,
    )
    Base.metadata.create_all(bind=engine)
    SessionLocal = sessionmaker(bind=engine, autoflush=False, autocommit=False, expire_on_commit=False)

    def _override_db():
        db = SessionLocal()
        try:
            yield db
        finally:
            db.close()

    app.dependency_overrides[get_db_session] = _override_db
    client = TestClient(app)
    token = base64.b64encode(b"ops_tester:StrongPass!123").decode("ascii")
    headers = {"Authorization": f"Basic {token}"}
    return client, headers, SessionLocal


def _seed_shipment(
    db,
    *,
    awb: str,
    brand: str = "UrbanCraft",
    reason_code: str = "CUSTOMER_NOT_REACHABLE",
    preferred_language: str = "en",
    tenant_key: str = "tenant_key_alpha",
) -> Shipment:
    ship, _ = upsert_ndr_event(
        db,
        NdrEventPayload(
            awb=awb,
            ndr_id=f"NDR-{awb}",
            reason_code=reason_code,
            attempt_no=1,
            courier_remark="Not reachable",
            brand=brand,
            payment_mode="COD",
            cod_amount=650,
            customer_name="Test Customer",
            customer_phone="+919876500001",
            address_line1="12 MG Road",
            city="Pune",
            pincode="411001",
            preferred_language=preferred_language,
        ),
        tenant_key_hash=hash_api_key(tenant_key),
    )
    assert ship.id is not None
    return ship


def test_kb_deduplication_and_duplicate_superseding(monkeypatch) -> None:
    client, headers, SessionLocal = _make_client_and_sessionmaker(monkeypatch)
    try:
        db = SessionLocal()
        # PII-containing raw message must be blocked by privacy filter rather than stored as a candidate
        blocked = record_pattern_candidate(
            db,
            raw_text="cancel order return please my phone 9876543210 flat 4B Pune 411001",
            language="en",
            proposed_intent="rto",
            slots={"rto_reason": "customer_requested_return"},
        )
        assert blocked is None

        # Safe cue-extractable message queues one candidate; duplicate signature returns the SAME pending row
        c1 = record_pattern_candidate(
            db,
            raw_text="please cancel order and return parcel",
            language="en",
            proposed_intent="rto",
            slots={"rto_reason": "customer_requested_return"},
        )
        c2 = record_pattern_candidate(
            db,
            raw_text="cancel order return parcel",
            language="en",
            proposed_intent="rto",
            slots={"rto_reason": "customer_requested_return"},
        )
        assert c1 is not None and c2 is not None
        assert c1.id == c2.id

        # Simulate pre-existing duplicate pending candidate row (like production id=2 & id=3)
        historical_dup = PatternCandidate(
            scrubbed_sample=c1.scrubbed_sample,
            proposed_pattern=c1.proposed_pattern,
            language=c1.language,
            proposed_intent=c1.proposed_intent,
            slots_json=c1.slots_json,
            status="pending_approval",
        )
        db.add(historical_dup)
        db.commit()
        db.refresh(historical_dup)

        res = client.get("/api/ops/patterns", headers=headers)
        assert res.status_code == 200
        data = res.json()
        by_id = {c["id"]: c for c in data["candidates"]}
        assert by_id[c1.id]["duplicate_of_id"] is None
        assert by_id[c1.id]["occurrence_count"] == 2
        assert by_id[historical_dup.id]["duplicate_of_id"] == c1.id
        assert by_id[c1.id]["created_at"] is not None

        # Approving c1 promotes ONE approved pattern and supersedes historical_dup
        r_app = client.post(f"/api/ops/patterns/candidates/{c1.id}/approve", headers=headers)
        assert r_app.status_code == 200
        approved_id = r_app.json()["approved_pattern_id"]

        assert (
            client.post(f"/api/ops/patterns/candidates/{c1.id}/approve", headers=headers).status_code
            == 409
        )
        assert (
            client.post(
                f"/api/ops/patterns/candidates/{historical_dup.id}/approve", headers=headers
            ).status_code
            == 409
        )

        db.expire_all()
        dup_refreshed = db.get(PatternCandidate, historical_dup.id)
        assert dup_refreshed is not None
        assert dup_refreshed.status == "rejected"
        assert str(dup_refreshed.reviewed_by or "").startswith("superseded_by_approval:")

        # Calling record_pattern_candidate after approval returns None (already active)
        assert (
            record_pattern_candidate(
                db,
                raw_text="cancel order return",
                language="en",
                proposed_intent="rto",
                slots={"rto_reason": "customer_requested_return"},
            )
            is None
        )

        # Duplicate POST /api/ops/patterns is blocked with 409
        allowlisted, _ = build_allowlisted_llm_representation(
            "please cancel order and return parcel",
            language="en",
            reason_code="CUSTOMER_NOT_REACHABLE",
            state="awaiting_reply",
        )
        assert allowlisted is not None
        r_dup_post = client.post(
            "/api/ops/patterns",
            json={
                "cue_tags": allowlisted.cue_tags,
                "language": "en",
                "intent": "rto",
                "rto_reason": "customer_requested_return",
            },
            headers=headers,
        )
        assert r_dup_post.status_code == 409

        # Deactivate & reactivate pattern toggle
        r_deact = client.post(f"/api/ops/patterns/{approved_id}/deactivate", headers=headers)
        assert r_deact.status_code == 200
        assert r_deact.json()["is_active"] is False

        r_act = client.post(f"/api/ops/patterns/{approved_id}/activate", headers=headers)
        assert r_act.status_code == 200
        assert r_act.json()["is_active"] is True
        db.close()
    finally:
        app.dependency_overrides.clear()
        get_settings.cache_clear()


def test_kb_lifecycle_runtime_matching_and_safety_precedence(monkeypatch) -> None:
    _, _, SessionLocal = _make_client_and_sessionmaker(monkeypatch)

    def _handler(request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("/opt-out"):
            return httpx.Response(200, json={"status": "opted_out", "opted_out": True})
        return httpx.Response(200, json={"status": "ok"})

    transport = httpx.MockTransport(_handler)
    try:
        db = SessionLocal()
        cand = record_pattern_candidate(
            db,
            raw_text="Dispatch after sunset works fine",
            language="en",
            proposed_intent="reattempt",
            slots={"day_offset": 1, "slot": "evening"},
        )
        assert cand is not None
        approved = approve_pattern_candidate(db, candidate_id=cand.id, approved_by="ops_lead")

        tms = TmsClient(
            api_key="tenant_key_alpha",
            base_url="https://sandbox.example.test",
            db=db,
            transport=transport,
        )
        orch = ConversationOrchestrator(db, tms, llm_api_key="")

        # 1. Active pattern resolves Gate 2 without Gemini calls
        s1 = _seed_shipment(db, awb="KB82D001")
        c1, _ = orch.start_outreach(s1)
        replies = asyncio.run(
            orch.handle_customer_message(c1, s1, "Please dispatch after sunset works fine")
        )
        assert len(replies) == 1
        db.refresh(c1)
        assert c1.state == "awaiting_confirmation"
        assert c1.pending_action == "reattempt"
        db.refresh(approved)
        assert approved.usage_count >= 1

        # 2. Deactivating pattern stops Gate 2 matching for a new conversation
        set_approved_pattern_active(db, pattern_id=approved.id, is_active=False)
        s2 = _seed_shipment(db, awb="KB82D002")
        c2, _ = orch.start_outreach(s2)
        asyncio.run(
            orch.handle_customer_message(c2, s2, "Please dispatch after sunset works fine")
        )
        db.refresh(c2)
        assert c2.state == "awaiting_reply"
        assert c2.pending_action is None

        # Re-activate for safety override tests
        set_approved_pattern_active(db, pattern_id=approved.id, is_active=True)

        # 3. Safety precedence: STOP beats approved pattern immediately & persists local suppression
        s3 = _seed_shipment(db, awb="KB82D003")
        c3, _ = orch.start_outreach(s3)
        asyncio.run(
            orch.handle_customer_message(c3, s3, "STOP messages dispatch after sunset")
        )
        db.refresh(c3)
        db.refresh(s3)
        assert c3.state == "resolved"
        assert c3.resolved_outcome == "opt_out"
        assert s3.opted_out is True

        # 4. Safety precedence: Human takeover blocks approved pattern matching
        s4 = _seed_shipment(db, awb="KB82D004")
        c4, _ = orch.start_outreach(s4)
        c4.assigned_mode = "human"
        db.commit()
        r_human = asyncio.run(
            orch.handle_customer_message(c4, s4, "Dispatch after sunset works fine")
        )
        assert r_human == []

        # 5. Safety precedence: Brand restriction blocks approved pattern intent
        db.add(
            BrandConfig(
                brand="NoReattemptBrand",
                tone="formal_polite",
                allowed_actions_json=["prepaid", "rto"],
                languages_json=["en"],
            )
        )
        db.commit()
        s5 = _seed_shipment(db, awb="KB82D005", brand="NoReattemptBrand")
        c5, _ = orch.start_outreach(s5)
        asyncio.run(
            orch.handle_customer_message(c5, s5, "Dispatch after sunset works fine")
        )
        db.refresh(c5)
        assert c5.pending_action is None
        assert c5.state == "awaiting_reply"
        db.close()
    finally:
        app.dependency_overrides.clear()
        get_settings.cache_clear()


def test_brand_policy_validation_case_insensitivity_and_pending_invalidation(monkeypatch) -> None:
    client, headers, SessionLocal = _make_client_and_sessionmaker(monkeypatch)
    try:
        # 1. Validation rejects invalid payloads
        assert (
            client.put(
                "/api/ops/brands/UrbanCraft",
                json={"tone": "helpful_concise", "allowed_actions": [], "languages": ["en"]},
                headers=headers,
            ).status_code
            == 422
        )
        assert (
            client.put(
                "/api/ops/brands/UrbanCraft",
                json={"tone": "helpful_concise", "allowed_actions": ["hack_tms"], "languages": ["en"]},
                headers=headers,
            ).status_code
            == 422
        )
        assert (
            client.put(
                "/api/ops/brands/%20%20%20",
                json={"tone": "helpful_concise", "allowed_actions": ["reattempt"], "languages": ["en"]},
                headers=headers,
            ).status_code
            == 422
        )

        # 2. Case-insensitive upsert does not create duplicate brands & deduplicates lists
        r1 = client.put(
            "/api/ops/brands/UrbanCraft",
            json={
                "tone": "formal_polite",
                "allowed_actions": ["reattempt", "reattempt", "prepaid"],
                "languages": ["hi", "en", "hi"],
            },
            headers=headers,
        )
        assert r1.status_code == 200
        assert r1.json()["allowed_actions"] == ["reattempt", "prepaid"]
        assert r1.json()["languages"] == ["hi", "en"]

        r2 = client.put(
            "/api/ops/brands/urbancraft",
            json={
                "tone": "warm_empathetic",
                "allowed_actions": ["prepaid", "address_update"],
                "languages": ["hi"],
            },
            headers=headers,
        )
        assert r2.status_code == 200
        brands_list = client.get("/api/ops/brands", headers=headers).json()
        assert len(brands_list) == 1

        # 3. Language restriction applied to initial outreach; unrelated brand untouched
        db = SessionLocal()
        s_uc = _seed_shipment(db, awb="BR82D001", brand="URBANCRAFT", preferred_language="en")
        s_other = _seed_shipment(db, awb="BR82D002", brand="OtherBrand", preferred_language="en")
        tms = TmsClient(
            api_key="tenant_key_alpha",
            base_url="https://sandbox.example.test",
            db=db,
        )
        orch = ConversationOrchestrator(db, tms, llm_api_key="")
        c_uc, outreach_uc = orch.start_outreach(s_uc)
        c_other, outreach_other = orch.start_outreach(s_other)
        assert c_uc.preferred_language == "hi"
        assert "नमस्ते" in outreach_uc
        assert c_other.preferred_language == "en"
        assert "Hi!" in outreach_other

        # 4. Mid-flight policy update blocks confirming a previously staged pending proposal
        now_ist = datetime(2026, 12, 25, 11, 0, tzinfo=ZoneInfo("Asia/Kolkata"))
        clock = BusinessClock(now_ist=now_ist, today_ist=now_ist.date(), strict_clock=True)
        stage, ctx = (
            ConversationStage.AWAITING_CONFIRMATION,
            ConversationContextModel(
                conversation_id="conv-test",
                shipment_identity="BR82D002",
                tenant_scope="t1",
                preferred_language="en",
                current_proposal=ActionProposal(
                    proposal_id="prop-1",
                    conversation_id="conv-test",
                    proposal_version=1,
                    action_type="reattempt",
                    summary_text="reattempt tomorrow morning",
                    normalized_payload={"date": "2026-12-26", "slot": "morning"},
                    created_at_iso=now_ist.isoformat(),
                    expires_at_iso=(now_ist + timedelta(hours=12)).isoformat(),
                ),
            ),
        )
        dec = process_turn(
            stage=stage,
            context=ctx,
            event=CustomerEvent(event_id="ev-confirm-after-ban", text="Yes confirm"),
            brand_policy=BrandPolicySnapshot(
                brand="OtherBrand",
                allow_reattempt=False,
                allow_address_update=True,
                allow_prepaid=True,
                allow_rto=True,
            ),
            clock=clock,
            interpretation=InterpretationResult(intent="confirm_pending", confidence="high"),
        )
        assert dec.detected_intent == "action_restricted"
        assert dec.execution_command is None
        assert dec.updated_context.current_proposal is None
        assert "brand_policy_restricted" in dec.reason_codes
        assert db.scalars(select(TmsIdempotencyRecord)).all() == []

        # 5. End-to-end orchestrator flow: policy restricted while awaiting_confirmation
        s_mid = _seed_shipment(db, awb="BR82D003", brand="MidChangeBrand", preferred_language="en")
        c_mid, _ = orch.start_outreach(s_mid)
        asyncio.run(orch.handle_customer_message(c_mid, s_mid, "tomorrow morning works"))
        db.refresh(c_mid)
        assert c_mid.state == "awaiting_confirmation"
        assert c_mid.pending_action == "reattempt"
        assert (
            client.put(
                "/api/ops/brands/midchangebrand",
                json={"tone": "formal_polite", "allowed_actions": ["prepaid", "rto"], "languages": ["en"]},
                headers=headers,
            ).status_code
            == 200
        )
        replies_mid = asyncio.run(orch.handle_customer_message(c_mid, s_mid, "Yes"))
        db.refresh(c_mid)
        assert len(replies_mid) == 1
        assert c_mid.pending_action is None
        assert c_mid.resolved_outcome is None
        assert db.scalars(select(TmsIdempotencyRecord)).all() == []
        db.close()
    finally:
        app.dependency_overrides.clear()
        get_settings.cache_clear()
