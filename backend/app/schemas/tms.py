"""Pydantic v2 schemas for TMS payloads, NDR ingestion, and deterministic validation."""

from __future__ import annotations

import re
from datetime import date, datetime, timedelta
from typing import Any, Literal
from zoneinfo import ZoneInfo

from pydantic import AliasChoices, BaseModel, ConfigDict, Field, ValidationInfo, field_validator

IST_TZ = ZoneInfo("Asia/Kolkata")
PINCODE_RE = re.compile(r"^\d{6}$")

NdrReasonCode = Literal[
    "CUSTOMER_NOT_REACHABLE",
    "ADDRESS_ISSUE",
    "FUTURE_DELIVERY_REQUESTED",
    "COD_NOT_READY",
    "CUSTOMER_REFUSED",
]
SlotType = Literal["morning", "afternoon", "evening"]
GoldAction = Literal[
    "reattempt",
    "address_update",
    "prepaid",
    "rto",
    "opt_out",
    "close_politely",
    "redirect",
    "no_promise",
    "no_reply",
]


def validate_ist_reattempt_date(
    target_date: date, *, today_ist: date | None = None
) -> date:
    """Enforce Asia/Kolkata today..+3 days window and prohibit Sundays."""
    reference_today = today_ist or datetime.now(IST_TZ).date()
    if target_date < reference_today:
        raise ValueError("Reattempt date cannot be in the past (Asia/Kolkata).")
    if target_date > reference_today + timedelta(days=3):
        raise ValueError("Reattempt date must be within 3 days from today (Asia/Kolkata).")
    if target_date.weekday() == 6:
        raise ValueError("Sundays are prohibited for reattempt delivery.")
    return target_date


def validate_indian_pincode(pincode: str) -> str:
    """Validate an Indian 6-digit pincode deterministically."""
    cleaned = pincode.strip()
    if not PINCODE_RE.match(cleaned):
        raise ValueError("Pincode must be an exact 6-digit numeric code.")
    return cleaned


class NdrCustomerSchema(BaseModel):
    """Customer block inside an NDR event payload."""

    model_config = ConfigDict(extra="ignore")

    name: str | None = None
    phone: str | None = None
    preferred_language: str | None = None


class NdrAddressSchema(BaseModel):
    """Address block inside an NDR event payload."""

    model_config = ConfigDict(extra="ignore")

    line1: str | None = None
    landmark: str | None = None
    city: str | None = None
    pincode: str | None = None


class NdrItemSchema(BaseModel):
    """Line item inside an NDR event payload."""

    model_config = ConfigDict(extra="ignore")

    sku: str | None = None
    name: str | None = None
    qty: int = 1


class NdrEventPayload(BaseModel):
    """Canonical NDR event payload from TMS feed or webhook."""

    model_config = ConfigDict(extra="ignore")

    ndr_id: str | None = None
    awb: str
    brand: str | None = None
    reason_code: str | None = None
    courier_remark: str | None = None
    attempt_no: int = 1
    attempted_at: datetime | None = None
    payment_mode: str | None = None
    cod_amount: float | None = None
    status: str | None = None
    customer: NdrCustomerSchema = Field(default_factory=NdrCustomerSchema)
    address: NdrAddressSchema = Field(default_factory=NdrAddressSchema)
    items: list[NdrItemSchema] = Field(default_factory=list)


class NdrFeedResponse(BaseModel):
    """Paginated response wrapper from GET /v1/ndr."""

    model_config = ConfigDict(extra="ignore")

    items: list[NdrEventPayload] | None = None
    events: list[NdrEventPayload] | None = None
    ndrs: list[NdrEventPayload] | None = None
    data: list[NdrEventPayload] | None = None
    results: list[NdrEventPayload] | None = None
    page: int | None = None
    per_page: int | None = None
    next_page: int | str | None = None

    def records(self) -> list[NdrEventPayload]:
        """Return whichever list field the TMS feed populated."""
        for candidate in (self.items, self.events, self.ndrs, self.data, self.results):
            if candidate is not None:
                return candidate
        return []


class PincodeServiceabilityResponse(BaseModel):
    """Response from GET /v1/pincodes/{pincode}."""

    model_config = ConfigDict(extra="ignore", populate_by_name=True)

    pincode: str | None = None
    serviceable: bool = Field(
        validation_alias=AliasChoices("serviceable", "is_serviceable")
    )
    city: str | None = None
    state: str | None = None


class ShipmentResponse(BaseModel):
    """Response from GET /v1/shipments/{awb}."""

    model_config = ConfigDict(extra="ignore")

    awb: str
    status: str | None = None
    payment_mode: str | None = None
    opted_out: bool | None = None
    reattempt_date: str | None = None
    slot: str | None = None
    next_attempt: dict[str, Any] | None = None
    rto_reason: str | None = None
    address: dict[str, Any] | None = None
    timeline: list[dict[str, Any]] = Field(default_factory=list)


class ReattemptRequest(BaseModel):
    """Write-back payload for POST /v1/shipments/{awb}/reattempt."""

    model_config = ConfigDict(extra="forbid")

    date: date
    slot: SlotType
    note: str = ""

    @field_validator("date")
    @classmethod
    def _check_ist_date(cls, value: date, info: ValidationInfo) -> date:
        today_ist = info.context.get("today_ist") if isinstance(info.context, dict) else None
        return validate_ist_reattempt_date(value, today_ist=today_ist)


class AddressUpdateRequest(BaseModel):
    """Write-back payload for POST /v1/shipments/{awb}/address."""

    model_config = ConfigDict(extra="forbid")

    line1: str = Field(min_length=1)
    landmark: str = ""
    city: str = Field(min_length=1)
    pincode: str

    @field_validator("pincode")
    @classmethod
    def _check_pincode(cls, value: str) -> str:
        return validate_indian_pincode(value)


class PaymentModeUpdateRequest(BaseModel):
    """Write-back payload for POST /v1/shipments/{awb}/payment-mode."""

    model_config = ConfigDict(extra="forbid")

    mode: Literal["prepaid"] = "prepaid"


class RtoRequest(BaseModel):
    """Write-back payload for POST /v1/shipments/{awb}/rto."""

    model_config = ConfigDict(extra="forbid")

    reason: str = Field(min_length=1)


class OptOutRequest(BaseModel):
    """Write-back payload for POST /v1/shipments/{awb}/opt-out."""

    model_config = ConfigDict(extra="ignore")
