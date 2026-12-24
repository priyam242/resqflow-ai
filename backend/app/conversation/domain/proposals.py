"""Versioned actionable proposals and context merge helpers."""

from __future__ import annotations

import hashlib
import json
import uuid
from datetime import datetime, timedelta
from typing import Any, Literal

from pydantic import BaseModel, Field

ProposalActionType = Literal["reattempt", "address_update", "prepaid", "rto"]
ProposalStatus = Literal["pending", "confirmed", "superseded", "cancelled", "expired", "executed"]


def canonical_payload_fingerprint(action_type: str, payload: dict[str, Any]) -> str:
    """Compute stable SHA-256 fingerprint for a normalized actionable payload."""
    canonical = json.dumps({"action_type": action_type, "payload": payload}, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()[:16]


class ActionProposal(BaseModel):
    """Versioned, expirable customer confirmation proposal."""

    proposal_id: str = Field(default_factory=lambda: str(uuid.uuid4()))
    conversation_id: str
    tenant_scope: str = "local_default"
    action_type: ProposalActionType
    normalized_payload: dict[str, Any] = Field(default_factory=dict)
    payload_fingerprint: str = ""
    proposal_version: int = 1
    created_at_iso: str
    expires_at_iso: str
    status: ProposalStatus = "pending"
    confirmation_ref: str | None = None

    @classmethod
    def create_new(
        cls,
        *,
        conversation_id: str,
        tenant_scope: str,
        action_type: ProposalActionType,
        normalized_payload: dict[str, Any],
        version: int,
        now_dt: datetime,
        ttl_hours: int = 48,
    ) -> ActionProposal:
        """Build a fresh versioned proposal bound to conversation and tenant."""
        fp = canonical_payload_fingerprint(action_type, normalized_payload)
        return cls(
            conversation_id=conversation_id,
            tenant_scope=tenant_scope,
            action_type=action_type,
            normalized_payload=dict(normalized_payload),
            payload_fingerprint=fp,
            proposal_version=version,
            created_at_iso=now_dt.isoformat(),
            expires_at_iso=(now_dt + timedelta(hours=ttl_hours)).isoformat(),
            status="pending",
        )

    def is_expired(self, now_dt: datetime) -> bool:
        """Check whether the proposal has passed its validity window."""
        try:
            exp = datetime.fromisoformat(self.expires_at_iso)
            if exp.tzinfo is None and now_dt.tzinfo is not None:
                exp = exp.replace(tzinfo=now_dt.tzinfo)
            return now_dt >= exp
        except ValueError:
            return True
