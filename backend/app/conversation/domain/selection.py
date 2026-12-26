"""Typed customer choices. Labels are for the transcript only, never parsed as consent."""
from datetime import date
from typing import Literal
from pydantic import BaseModel, ConfigDict, Field
from .events import InterpretationResult
from ...schemas.tms import validate_ist_reattempt_date


class SelectionError(ValueError):
    pass


class CustomerSelection(BaseModel):
    model_config = ConfigDict(extra="forbid")
    revision: int = Field(ge=0, strict=True)
    choice: Literal["schedule", "prepaid", "return", "agent", "address", "stop", "accept", "decline"]
    day: date | None = None
    slot: Literal["morning", "afternoon", "evening"] | None = None
    target: Literal["reattempt", "rto", "address_update", "prepaid"] | None = None

    def interpret(self, *, revision, state, pending, owner, resolved, today, language):
        if revision != self.revision:
            raise SelectionError("Conversation changed. Refresh and review the latest options.")
        action = self.choice
        if action != "schedule" and (self.day or self.slot):
            raise SelectionError("Unexpected date or slot.")
        if action not in ("accept", "decline") and self.target:
            raise SelectionError("Unexpected confirmation target.")
        if action == "stop":
            return "STOP", None
        if owner != "ai" or resolved or state in ("resolved", "human_active", "opted_out"):
            raise SelectionError("This conversation is no longer available for automated actions.")
        confirming = state == "awaiting_confirmation"
        if action in ("accept", "decline"):
            if not confirming or not self.target or pending != self.target:
                raise SelectionError("Review the current proposal before confirming.")
        elif confirming and action != "agent":
            raise SelectionError("Decline the current proposal before changing it.")

        fields = {}
        if action == "schedule":
            if not self.day or not self.slot or self.day <= today:
                raise SelectionError("Select an available future date and slot.")
            try:
                validate_ist_reattempt_date(self.day, today_ist=today)
            except ValueError as exc:
                raise SelectionError("Select a valid non-Sunday delivery date within three days.") from exc
            fields = {"date": self.day.isoformat(), "slot": self.slot, "date_explicitly_provided": True}
        intent, label = {
            "schedule": ("reattempt", f"{self.day} {self.slot}"),
            "return": ("rto", "Cancel my order"),
            "prepaid": ("prepaid", "Pay online"),
            "agent": ("human_request", "Talk to a human agent"),
            "address": ("human_request", "Agent help with my delivery address"),
            "accept": ("confirm_pending", "Yes"),
            "decline": ("reject_pending", "No"),
        }[action]
        return label, InterpretationResult(intent=intent, entities=fields, confidence="high",
            requires_clarification=False, source="rule", reason_codes=["structured_customer_selection"])
