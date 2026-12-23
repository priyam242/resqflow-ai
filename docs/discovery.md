# ResQFlow AI — Discovery & Pilot Problem Framing

## 1. Problem Statement
Approximately 18% of Cash-on-Delivery (COD) shipments fail on the first delivery attempt across 2,000 D2C brands, leading to a 31% pilot Return-to-Origin (RTO) rate. Each RTO costs INR 150–200 in reverse logistics and lost margin. A 40-person operations desk manually calls customers after Non-Delivery Reports (NDRs) and reaches only about 35% of recipients, leaving recoverable shipments unresolved.

## 2. Users
- **COD Customers:** Recipients needing simple reattempt scheduling, address clarification, or cancellation in English, Hindi, Hinglish, or Tamil.
- **Operations Desk Agents:** 40-person team handling escalations, manual takeovers, and edge-case deliveries.
- **Operations / Logistics Managers:** Stakeholders tracking RTO reduction, outreach latency, reattempt success, and cost per rescued shipment.

## 3. Current Workflow
1. Courier marks COD shipment as failed (NDR event).
2. NDR enters the operations queue.
3. Operations staff manually call customers during desk hours.
4. ~35% of customers are reached; unreached or delayed shipments expire into RTO (31% pilot baseline).

## 4. Proposed Workflow
1. ResQFlow AI ingests NDR events from the Transportation Management System (TMS) via polling/webhooks.
2. Within 30 minutes, the system initiates a multilingual WhatsApp-style conversation (English, Hindi, Hinglish, Tamil).
3. Deterministic consent, safety, and date-slot rules validate inputs; an external LLM is invoked only for unfamiliar or ambiguous messages, returning Pydantic-validated structured intent.
4. Only after explicit customer confirmation does deterministic backend code execute idempotent TMS updates (respecting `Asia/Kolkata` today-to-+3-days, non-Sunday, and morning/afternoon/evening rules).
5. Unresolved, abusive, opted-out (`STOP`), or post-reminder cases escalate cleanly to the operations console for human takeover.

## 5. Pilot Goals and Measurable Metrics
| Metric | Baseline / Threshold | Pilot Target |
| :--- | :--- | :--- |
| Pilot RTO rate | 31% baseline | Below 24% within 4 weeks |
| Initial customer outreach | Manual queue | Within 30 minutes of NDR |
| Median resolution time | Multi-hour manual | Under 2 hours |
| Reattempt success rate | — | Above 70% |
| Cost per rescued shipment | INR 10 threshold | Tracked against INR 150–200 RTO cost |

## 6. Scope and Non-Scope
**In Scope (Full Pilot):** Automated multilingual outreach, deterministic state machine + constrained LLM intent parsing, confirmed TMS shipment updates, operations console with human takeover, and gated evaluation endpoints.
**Out of Scope:** Unconfirmed shipment writes, AI-generated payment links (TMS owns payment links), promises of refunds/discounts/free delivery, Sunday reattempts, vector databases, heavy local LLMs, and sending customer PII (phone numbers or addresses) to external LLMs.

## 7. Assumptions
- TMS sandbox APIs remain reachable via Bearer authentication within 30 requests/minute per API key.
- Customer phone numbers and preferred language metadata are available on NDR records when present.
- Delivery hubs operate Monday–Saturday in `Asia/Kolkata` across morning, afternoon, and evening slots.

## 8. Risks and Mitigations
- **Dropped Webhooks / Lost Write Responses:** Poll TMS for reconciliation and persist a single `Idempotency-Key` per logical action across retries.
- **Rate Limiting (HTTP 429) & Transient Errors:** Honor `Retry-After` headers and apply bounded exponential backoff.
- **LLM Hallucination or Unsafe Writes:** Keep AI strictly read/interpret-only with Pydantic validation; enforce deterministic confirmation gates before any TMS write.
- **PII Exposure or Customer Fatigue:** Mask PII in logs, strip phone/address before LLM calls, enforce `STOP` opt-out, and cap automated reminders at one before human escalation.

## 9. Reattempt Scheduled vs. Actual Delivery
Scheduling a reattempt via TMS is an **intermediate action**, not a rescued shipment. A shipment is counted as **rescued** only when downstream TMS reconciliation confirms final successful COD delivery (not merely `reattempt_scheduled`), because customers may still be unavailable or refuse COD on the reattempt.

## 10. Cost-Per-Rescued-Shipment Measurement
$$\text{Cost per Rescued Shipment} = \frac{\text{LLM API Cost} + \text{Messaging Cost} + \text{Compute / Ops Escalation Cost}}{\text{Confirmed Delivered Rescued Shipments}}$$
Operations evaluates this metric against the **INR 10** threshold (versus INR 150–200 RTO loss per failed shipment).

## 11. Measurement Limitations
- **Measurement Status:** Local offline evaluation runs against simulated TMS and SQLite; live Neon PostgreSQL persistence, live TMS writes, and empirical delivery recovery rates remain unverified until production rollout.
- **Attribution Window:** Final delivery confirmation lags reattempt scheduling by 1–3+ days.
- **Missing Metadata:** Missing language preferences or unreachable numbers constrain automated contact rates independently of conversation quality.
