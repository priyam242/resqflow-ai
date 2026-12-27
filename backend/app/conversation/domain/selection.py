"""Typed customer choices. Labels are for the transcript only, never parsed as consent."""
from datetime import date
from typing import Literal
from pydantic import BaseModel, ConfigDict, Field, model_validator
from .events import InterpretationResult
from ...schemas.tms import validate_ist_reattempt_date


class SelectionError(ValueError):
    pass


class DeliveryAddress(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    line1: str = Field(min_length=3, max_length=160, pattern=r"^[^\r\n\x00]+$")
    landmark: str = Field(min_length=2, max_length=80, pattern=r"^[^\r\n\x00]+$")
    city: str = Field(min_length=2, max_length=80, pattern=r"^[^\r\n\x00]+$")
    pincode: str = Field(pattern=r"^[1-9][0-9]{5}$")


class CustomerSelection(BaseModel):
    model_config = ConfigDict(extra="forbid")
    revision: int = Field(ge=0, strict=True)
    language: Literal["en", "hi", "hinglish", "ta"] | None = None
    choice: Literal["schedule", "prepaid", "return", "agent", "address", "stop", "accept", "decline"]
    day: date | None = None
    slot: Literal["morning", "afternoon", "evening"] | None = None
    target: Literal["reattempt", "rto", "address_update", "prepaid"] | None = None

    address: DeliveryAddress | None = None

    @model_validator(mode="after")
    def restrict_address_fields(self):
        if self.address is not None and self.choice != "address":
            raise ValueError("Unexpected delivery address.")
        return self

    def transcript(self, language: str | None, canonical: str) -> str:
        """Localize only the stored selection echo. Keep STOP and the engine input canonical."""
        if self.address is not None:
            return {"hi": "नया पता जाँचें", "ta": "புதிய முகவரியைச் சரிபார்க்கவும்",
                    "hinglish": "Naya address check karein"}.get(language or "", canonical)
        labels = {
            "hi": {"prepaid": "ऑनलाइन भुगतान", "return": "ऑर्डर रद्द करें",
                   "address": "पते के लिए मदद लें", "agent": "एजेंट से बात करें",
                   "accept": "पुष्टि करें", "decline": "वापस जाएँ",
                   "morning": "सुबह", "afternoon": "दोपहर", "evening": "शाम"},
            "hinglish": {"prepaid": "Online pay karein", "return": "Order cancel karein",
                         "address": "Address ki help lein", "agent": "Agent se baat karein",
                         "accept": "Confirm karein", "decline": "Wapas",
                         "morning": "Subah", "afternoon": "Dopahar", "evening": "Shaam"},
            "ta": {"prepaid": "இணையத்தில் செலுத்து", "return": "ஆர்டரை ரத்து செய்",
                   "address": "முகவரி உதவி", "agent": "முகவரிடம் பேசு",
                   "accept": "உறுதி செய்", "decline": "பின்செல்",
                   "morning": "காலை", "afternoon": "மதியம்", "evening": "மாலை"},
        }.get(language or "", {})
        if self.choice == "schedule" and self.slot in labels:
            return f"{self.day} {labels[self.slot]}"
        return labels.get(self.choice, canonical)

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
        if action == "address" and self.address is not None:
            # Pass structured fields only to the local engine. Never parse them as commands.
            fields = self.address.model_dump()
        intent, label = {
            "schedule": ("reattempt", f"{self.day} {self.slot}"),
            "return": ("rto", "Cancel my order"),
            "prepaid": ("prepaid", "Pay online"),
            "agent": ("human_request", "Talk to a human agent"),
            "address": (("address_update", "Review my new delivery address") if self.address
                        else ("human_request", "Agent help with my delivery address")),
            "accept": ("confirm_pending", "Yes"),
            "decline": ("reject_pending", "No"),
        }[action]
        return label, InterpretationResult(intent=intent, entities=fields, confidence="high",
            requires_clarification=False, source="rule", reason_codes=["structured_customer_selection"])
