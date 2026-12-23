# ResQFlow AI — 20-Minute Live AI Walkthrough Study Guide

> **Weightage:** 50% of Round 2 score. Every answer below maps directly to real code in this repository so you can open the exact file and explain every line confidently.

---

## 1. Mandatory Brief Question #1: Role-Play with Ritu Malhotra (Operations Head)

**Scenario:** *"A customer says our automated system rescheduled their COD parcel for Sunday or double-booked a delivery after a network glitch. How can a wrong reschedule happen in an NDR system, how did ResQFlow AI prevent it, and how can Operations take over immediately?"*

### Answer Structure (English + Hinglish Notes)
1. **Acknowledge & Explain Root Causes (Empathy + Engineering Clarity):**
   - In naive NDR bots, wrong reschedules happen in three ways:
     1. **Unconfirmed LLM Tool Calling:** An LLM guesses `"kal"` or `"Sunday"` and fires the TMS API directly without customer confirmation or IST calendar validation.
     2. **Lost Write HTTP Responses (Double-Booking):** A `POST /reattempt` succeeds on the TMS server, the socket drops (`ReadTimeout`), and a naive retry creates a second booking.
     3. **Outdated State / Hostile Thread:** AI keeps replying even after a human agent starts handling the ticket or after a customer asks to `STOP`.
   - *Hinglish cue:* "Ritu ji, teen jagah galti ho sakti hai — LLM bina confirmation ke write kar de, network timeout par retry double-booking kar de, ya Sunday/out-of-range date chali jaaye. Humne teeno ko deterministic Python code se lock kiya hai."

2. **How We Prevented Each Failure in Code (Show Exact Files):**
   - **No Unconfirmed Writes & IST Sunday Guard:**
     - [rules_engine.py](file:///D:/resqflow-ai/backend/app/intelligence/rules_engine.py) (`validate_ist_reattempt_date` in [schemas/tms.py](file:///D:/resqflow-ai/backend/app/schemas/tms.py)) strictly checks `Asia/Kolkata` `today` through `+3 days` and blocks `weekday() == 6` (Sunday) **before** any TMS call. If Sunday is requested, [orchestrator.py](file:///D:/resqflow-ai/backend/app/intelligence/orchestrator.py) proposes the nearest valid non-Sunday date and waits in `state = "awaiting_confirmation"`.
   - **Zero Double-Booking on Lost Responses:**
     - [client.py](file:///D:/resqflow-ai/backend/app/tms/client.py) (`_execute_idempotent_write`) persists a UUID `Idempotency-Key` in `TmsIdempotencyRecord` **before** sending the `POST`. If the response times out or returns `5xx`, it queries `GET /v1/shipments/{awb}` (`_try_reconcile_shipment`) first; if the TMS already applied the write, it marks `status = "reconciled"` and **never re-POSTs**.
   - **Instant Human Takeover:**
     - In the Operations Console (or `POST /api/ops/conversations/{id}/takeover`), setting `assigned_mode = "human"` immediately pauses all AI auto-replies in `ConversationOrchestrator.handle_customer_message()`. Operators can send manual replies or execute explicit TMS write-backs with full timeline visibility.

---

## 2. Mandatory Brief Question #2: 5-Day Scoping & Architecture Trade-Offs

**Question:** *"Why did you build the 3-Gate Adaptive Intelligence pipeline instead of an all-LLM agent with vector databases or automatic self-learning classifiers?"*

### Key Trade-Offs (Backed by Measured Data)
- **Cost & Latency vs. ₹10 Benchmark:**
  - All-LLM tool-calling on every turn adds latency (1–2s/turn) and token cost. In our offline simulated 300-conversation evaluation (`docs/eval_report.json`), **Gate 1 (Deterministic Python Rules, 60.85%)** + **deterministic templates/guardrails (39.15%)** resolved all 300 cases with **0% Gate 2 patterns seeded** and **₹0.00 estimated Gemini LLM token cost** (`183` actioned intents; `confirmed_deliveries_count=null`, `under_inr_10_threshold=null` because simulated intents exclude physical delivery confirmation as well as messaging, compute, and ops desk costs). **Gate 3 (Gemini Fallback)** is reserved strictly for cue-bearing novel expressions.
- **Zero Hallucinated Writes & Policy Safety:**
  - LLMs cannot be trusted to validate 6-digit Indian pincodes, `Asia/Kolkata` Sunday rules, or resist social-engineering prompts demanding discounts/refunds. Python deterministically owns [guardrails.py](file:///D:/resqflow-ai/backend/app/safety/guardrails.py), date/pincode schemas, confirmation state transitions, and TMS writes.
- **PII Legal Compliance:**
  - Customer phone numbers and street addresses (`line1`) are **never** sent to Gemini. Local regex in [rules_engine.py](file:///D:/resqflow-ai/backend/app/intelligence/rules_engine.py) extracts `line1`, `landmark`, and `pincode` locally across English, Hindi, Hinglish, and Tamil, and [pii.py](file:///D:/resqflow-ai/backend/app/safety/pii.py) scrubs phones/Bearer tokens before Gate 3 or logging.
- **Safe Human-in-the-Loop Learning (No Blind Auto-Learning):**
  - Instead of a vector DB or unreviewed auto-fine-tuning (which causes policy drift), Gate 3 writes PII-scrubbed `PatternCandidate` rows (`status="pending_approval"`). Operators approve them in the **Adaptive Pattern KB** tab before Gate 2 activates them.

---

## 3. Mandatory Brief Question #3: Week-1 Rollout Metrics

**Question:** *"In Week 1 of production rollout, what exact metrics do you monitor to prove business impact and operational safety?"*

1. **Primary Recovery & Funnel Metrics (Computed in `GET /api/ops/metrics`):**
   - **Outreach Latency:** Time from NDR ingestion (`ndr_ingested`) to initial outreach (`outreach_sent`) — target **< 30 minutes**.
   - **Customer Contact & Engagement Rate:** % of failed shipments receiving a reply vs. the **~35%** manual ops baseline.
   - **Median Resolution Time:** Median `(resolved_at - started_at)` — target **< 2 hours**.
   - **Reattempt Scheduled vs. Actual Delivery (Crucial Distinction!):** `reattempt_scheduled` is only an *intermediate* action; true **Rescued Shipments** and **RTO Rate** (31% baseline → **< 24%** 4-week target, **> 70%** reattempt success) are reconciled 1–3 days later via downstream TMS polling (`GET /v1/shipments/{awb}`).
2. **Unit Economics Metric:**
   - **Cost per Rescued Shipment:** `(LLM API cost + messaging + ops escalation) / confirmed rescued shipments` — strictly monitored against the **₹10** threshold (vs. ₹150–200 RTO loss).
3. **Safety & Reliability Guardrail Metrics:**
   - **Double-Booking Count:** Must be **0** (verified via `TmsIdempotencyRecord`).
   - **STOP Opt-Out Compliance:** Must be **100%** (0 outbound messages/voice calls after `opted_out == True`).
   - **Human Takeover / Escalation Rate & Gate 1/2/3 Split:** Tracks what % of traffic falls back to Gate 3 LLM or human ops so new phrases can be promoted to Gate 2.

---

## 4. Deep Code Q&A Cheat-Sheet & Real War-Stories

| Topic | Exact File & Function | Key Talking Point |
| :--- | :--- | :--- |
| **Tamil Virama Regex Bug (Real Eval Catch!)** | [rules_engine.py](file:///D:/resqflow-ai/backend/app/intelligence/rules_engine.py) (`_extract_structured_address`) | On our first strict 300-case eval run, accuracy was `98.0%` (6 Tamil `address_update` cases missed `landmark`). Root cause: Tamil `"அருகில்"` ends in virama `\u0BCD` (a Unicode combining mark `\W`), so Python `\b` failed! Replacing `\b` with lookahead `(?=\s\|,\|$\|[।.])` brought accuracy to **300/300 (`100.0%`)**. |
| **Multi-Tenant Isolation** | [shipment.py](file:///D:/resqflow-ai/backend/app/models/shipment.py), [ndr_ingestion.py](file:///D:/resqflow-ai/backend/app/services/ndr_ingestion.py) | Sandbox tenants share sample AWBs (`DLVSAMPLE100000`). Composite `UniqueConstraint("tms_api_key_hash", "awb")` ensures concurrent judge evaluations never collide. |
| **Restart-Safe Encrypted Eval Keys** | [crypto.py](file:///D:/resqflow-ai/backend/app/safety/crypto.py), [eval_routes.py](file:///D:/resqflow-ai/backend/app/api/eval_routes.py) | Pure-stdlib `PBKDF2-HMAC` + `HMAC-SHA256` encrypts `tms_api_key` into `Conversation.encrypted_tms_key` (survives Render restarts without unsigned C-extension DLLs; L1 dict caches decrypted keys). |
| **Rate Limit & Lost Write Reconciliation** | [rate_limiter.py](file:///D:/resqflow-ai/backend/app/tms/rate_limiter.py), [client.py](file:///D:/resqflow-ai/backend/app/tms/client.py) | `PerKeyRateLimiter` enforces `<= 30 req/min` per API key via `asyncio.Lock` + sliding `deque`. `TmsClient` honors `Retry-After` on 429, exponential backoff on 5xx, and reconciles via `GET /v1/shipments/{awb}` on timeouts. |
| **Neon / PgBouncer Pooler Safety** | [database.py](file:///D:/resqflow-ai/backend/app/database.py) (`create_db_engine`) | Uses `postgresql+psycopg://` preserving SSL query params (`sslmode=require`), `pool_pre_ping=True`, `pool_recycle=300`, and `prepare_threshold=None` for Neon direct and pooled (`-pooler`) connections, while failing closed on session advisory locks in pooled mode. |
