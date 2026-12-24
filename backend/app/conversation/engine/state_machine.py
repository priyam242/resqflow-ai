"""Centralized conversation state transition authorization and guards."""

from __future__ import annotations

from ..domain.state import ConversationStage

# Authorized state transitions across the entire ResQFlow AI platform.
_ACTIVE_CONVERSATION_STAGES: set[ConversationStage] = {
    ConversationStage.AWAITING_REPLY,
    ConversationStage.UNDERSTANDING_INTENT,
    ConversationStage.AWAITING_DATE,
    ConversationStage.AWAITING_SLOT,
    ConversationStage.AWAITING_ADDRESS,
    ConversationStage.AWAITING_PINCODE,
    ConversationStage.AWAITING_CONFIRMATION,
    ConversationStage.HUMAN_ACTIVE,
    ConversationStage.OPTED_OUT,
    ConversationStage.FAILED_REVIEW,
}

AUTHORIZED_TRANSITIONS: dict[ConversationStage, set[ConversationStage]] = {
    ConversationStage.NDR_RECEIVED: {
        ConversationStage.AWAITING_REPLY,
        ConversationStage.HUMAN_ACTIVE,
        ConversationStage.OPTED_OUT,
    },
    ConversationStage.AWAITING_REPLY: set(_ACTIVE_CONVERSATION_STAGES),
    ConversationStage.UNDERSTANDING_INTENT: set(_ACTIVE_CONVERSATION_STAGES),
    ConversationStage.AWAITING_DATE: set(_ACTIVE_CONVERSATION_STAGES),
    ConversationStage.AWAITING_SLOT: set(_ACTIVE_CONVERSATION_STAGES),
    ConversationStage.AWAITING_ADDRESS: set(_ACTIVE_CONVERSATION_STAGES),
    ConversationStage.AWAITING_PINCODE: set(_ACTIVE_CONVERSATION_STAGES),
    ConversationStage.AWAITING_CONFIRMATION: {
        *_ACTIVE_CONVERSATION_STAGES,
        ConversationStage.EXECUTION_PENDING,
        ConversationStage.EXECUTING,
    },
    ConversationStage.EXECUTION_PENDING: {
        ConversationStage.EXECUTING,
        ConversationStage.RECONCILING,
        ConversationStage.RESOLVED,
        ConversationStage.AWAITING_PINCODE,
        ConversationStage.HUMAN_ACTIVE,
        ConversationStage.OPTED_OUT,
        ConversationStage.FAILED_REVIEW,
    },
    ConversationStage.EXECUTING: {
        ConversationStage.EXECUTING,
        ConversationStage.RECONCILING,
        ConversationStage.RESOLVED,
        ConversationStage.AWAITING_PINCODE,
        ConversationStage.AWAITING_REPLY,
        ConversationStage.HUMAN_ACTIVE,
        ConversationStage.OPTED_OUT,
        ConversationStage.FAILED_REVIEW,
    },
    ConversationStage.RECONCILING: {
        ConversationStage.RECONCILING,
        ConversationStage.RESOLVED,
        ConversationStage.HUMAN_ACTIVE,
        ConversationStage.OPTED_OUT,
        ConversationStage.FAILED_REVIEW,
    },
    ConversationStage.RESOLVED: {
        ConversationStage.RESOLVED,
        ConversationStage.OPTED_OUT,
        ConversationStage.HUMAN_ACTIVE,
    },
    ConversationStage.HUMAN_ACTIVE: {
        ConversationStage.HUMAN_ACTIVE,
        ConversationStage.AWAITING_REPLY,
        ConversationStage.AWAITING_DATE,
        ConversationStage.AWAITING_SLOT,
        ConversationStage.AWAITING_PINCODE,
        ConversationStage.AWAITING_CONFIRMATION,
        ConversationStage.RESOLVED,
        ConversationStage.OPTED_OUT,
        ConversationStage.FAILED_REVIEW,
    },
    ConversationStage.OPTED_OUT: {
        ConversationStage.OPTED_OUT,
    },
    ConversationStage.FAILED_REVIEW: {
        ConversationStage.FAILED_REVIEW,
        ConversationStage.HUMAN_ACTIVE,
        ConversationStage.AWAITING_REPLY,
        ConversationStage.OPTED_OUT,
    },
}


class InvalidStateTransitionError(ValueError):
    """Raised when an unauthorized state transition is attempted."""


def authorize_transition(
    current: ConversationStage,
    target: ConversationStage,
    *,
    opted_out: bool = False,
) -> ConversationStage:
    """Validate and authorize a canonical state transition.

    Enforces two absolute invariants:
    - Once opted_out is True (or current == OPTED_OUT), transitions may NEVER leave OPTED_OUT.
    - Every transition must exist in AUTHORIZED_TRANSITIONS.
    """
    if opted_out or current == ConversationStage.OPTED_OUT:
        if target != ConversationStage.OPTED_OUT:
            raise InvalidStateTransitionError(
                f"Illegal transition from {current.value} to {target.value} while opted out."
            )
        return ConversationStage.OPTED_OUT

    allowed = AUTHORIZED_TRANSITIONS.get(current, set())
    if target not in allowed:
        raise InvalidStateTransitionError(
            f"Unauthorized state transition: {current.value} -> {target.value}"
        )
    return target
