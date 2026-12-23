# ResQFlow AI — Discovery & Two-Page Pilot Plan

## 1. Business Problem & Users
Approximately 18% of Cash-on-Delivery (COD) orders across 2,000 D2C brands fail first-attempt delivery (Non-Delivery Reports / NDRs), driving a 31% pilot Return-to-Origin (RTO) baseline and INR 150–200 two-way freight loss per RTO.

- **COD Customers:** Recipients resolving missed deliveries in English, Devanagari Hindi, Hinglish, or Tamil.
- **Operations Desk Agents (40-person team):** Desk agents reviewing escalations, human takeovers, and cue pattern approvals.
- **Logistics / Ops Leads:** Decision-makers tracking RTO reduction, outreach latency, and AI cost per rescued shipment.

## 2. Current Manual Process vs. ResQFlow Flow
**Current:** Courier flags NDR → spreadsheet queue → manual phone calls during desk hours (~35% reach rate; late callbacks expire to RTO).  
**ResQFlow:** Paginated TMS polling/eval ingestion → automated multilingual chat outreach → deterministic Python guardrails & rules (`Gate 1`) + human-approved cue KB (`Gate 2`) + allowlisted cue-only Gemini fallback (`Gate 3`) → explicit customer consent → idempotent TMS write-back (`Idempotency-Key` + `GET` reconciliation) → single reminder + clean human escalation.

## 3. Defined Scope & Exclusions
**In Scope:** Automated multilingual NDR recovery (reattempt scheduling, address + pincode verification, COD-to-prepaid link trigger, confirmed RTO), consent-first TMS sync, Operations Console with Human Takeover & simulated IVR script fallback, and automated `/api/eval/*` judge endpoints.  
**Exclusions:** Unconfirmed TMS mutations, AI-generated payment links, discount/refund/free-delivery promises, Sunday reattempts, vector DBs, local heavy LLMs, real telephony voice dialing, and forwarding customer PII (names, numbers, street addresses, or free-form chat) to external LLMs.

## 4. Success Metrics & Measurement Honesty
| Metric | Current Baseline | Pilot Target | Honest Measurement Boundary |
| :--- | :--- | :--- | :--- |
| RTO Rate | 31% | < 24% in 4 weeks | Measured across live downstream delivery outcomes |
| Initial Outreach | Manual desk lag | < 30 min from NDR | Requires active polling worker or webhook delivery |
| Median Resolution | Multi-hour manual | < 2 hours | Measured from outreach start to `resolved_at` |
| Reattempt Success | ~35% reach rate | > 70% | Reattempt scheduled is intermediate, **not** physical delivery |
| Cost / Rescued | N/A | < INR 10 vs INR 150–200 RTO | Requires confirmed delivered count (`N/A` until carrier feed exists) |

## 5. Key Risks & Mitigations
- **Duplicate Bookings / Slow TMS 500s:** Persist UUID `Idempotency-Key` per tenant-action fingerprint; check `GET /v1/shipments/{awb}` before retrying (`RateLimiter`: 30 req/min/key).
- **LLM Hallucination or Data Leakage:** Send strictly 6 allowlisted cue tags (`0` PII/history); validate JSON via Pydantic v2; require explicit customer consent in Python before any TMS POST.
- **Compliance & Fatigue:** `STOP` persists locally first (even if TMS fails), stops all future outreach/reminders, and limits nudges to 1 polite reminder before human escalation.

## 6. Week-One Rollout Plan (Days 1–5)
- **Days 1–2 (Foundation & Integration):** Provision Neon PostgreSQL, configure `TMS_BASE_URL` and per-tenant isolation, validate paginated `GET /v1/ndr` ingestion, pincode checks, and idempotent TMS write-back reconciliation against the official sandbox.
- **Day 3 (Multilingual Rules & Safety):** Deploy `en`/`hi`/`hinglish`/`ta` rules, contextual negation/ambiguity confirmation engine, allowlisted Gate 3 Gemini fallback, and 1-reminder -> ops escalation worker.
- **Day 4 (Ops Console & Guardrails):** Roll out authenticated Global-Admin UI for human takeover, cue pattern review/approval (`Gate 2`), and brand tone/action rules without auto-activating unreviewed AI rules.
- **Day 5 (Shadow Audit & Controlled Launch):** Enable automated judge endpoints (`EVAL_ENABLED=true`), run sandbox readback & DB reconciliation checks across all 4 languages, document worker/sandbox boundaries, and begin shadow monitoring with human desk review enabled.
