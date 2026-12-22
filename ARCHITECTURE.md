# ResQFlow AI — Architecture Specification

> **Status Legend:** Every component below reflects local prototype code (incomplete checkpoint — **not** production-ready). Automated tests run against **mocked TMS/Gemini transports and SQLite**; real **TMS sandbox, Gemini API, Supabase PostgreSQL, and Render** integrations remain **unverified**. Scheduled reattempts/actions represent customer-confirmed intents, **not** confirmed deliveries. See `README.md` for known security, privacy, scheduling, and concurrency limitations.

## 1. Adaptive Intelligence Pipeline (Planned)

```mermaid
flowchart TD
    Msg["CUSTOMER MESSAGE (EN / HI / Hinglish / TA)"] --> Safety["Safety & Opt-Out Check (STOP / Abuse / Off-Topic / PII Mask)"]
    Safety --> Ctx["Conversation Context Loader"]
    Ctx --> G1["Gate 1: Deterministic Python Rules (Match?)"]
    G1 -->|"Yes"| Val["Deterministic Python Validation (IST Dates / Pincode / Slots)"]
    G1 -->|"No"| G2["Gate 2: Human-Approved Patterns Knowledge Base (Match?)"]
    G2 -->|"Yes"| Val
    G2 -->|"No"| G3["Gate 3: External AI Fallback (Gemini - PII-Masked -> Pydantic JSON)"]
    G3 --> Val
    G3 -->|"PII-Free Candidate"| Learn["Human Approval in Ops Console -> Knowledge Base"]
    Val --> Confirm["Explicit Customer Confirmation Engine"]
    Confirm -->|"Confirmed"| TMS["Idempotent TMS Write-Back (Bearer + Idempotency-Key)"]
    Confirm -->|"Needs Reply / Clarification"| Resp["Template-Based Multilingual Final Response"]
    TMS --> Resp
    TMS --> DB["Supabase PostgreSQL (SQLAlchemy 2)"]
```

## 2. Implemented vs. Planned Components

| Component | Path | Status | Responsibility |
| :--- | :--- | :--- | :--- |
| FastAPI App & Health | `backend/app/main.py`, `backend/app/api/health.py` | **Implemented (Phase 1)** | App factory, CORS setup, `GET /api/health` returning `{"status": "ok", "service": "resqflow-ai"}` |
| Settings Config | `backend/app/config.py` | **Implemented (Phase 1)** | Pydantic Settings with safe defaults and `repr=False` on secret fields |
| Dataset Profiler | `scripts/profile_pilot.py` | **Implemented (Phase 1)** | Streaming non-PII JSONL aggregate profiler for local pilot packs |
| PII Masking & Safe Logging | `backend/app/safety/pii.py` | **Implemented (Phase 2)** | Phone/name/address/Bearer token masking and automatic log scrubbing filter |
| Database & ORM Models | `backend/app/database.py`, `backend/app/models/` | **Implemented (Phase 2)** | SQLAlchemy 2 engine (PostgreSQL / SQLite) and 8 ORM tables incl. `TmsIdempotencyRecord` & `ApprovedPattern` |
| TMS Schemas & Validators | `backend/app/schemas/tms.py` | **Implemented (Phase 2)** | Pydantic v2 payloads + deterministic IST (`Asia/Kolkata`) date & 6-digit pincode rules |
| TMS Client & Limiter | `backend/app/tms/client.py`, `rate_limiter.py` | **Implemented (Phase 2)** | 30 req/min/key limiter, `Retry-After` & backoff, pincode check, persisted `Idempotency-Key` & lost-response reconciliation |
| NDR Ingestion & Webhook | `backend/app/services/ndr_ingestion.py`, `api/webhooks.py` | **Implemented (Phase 2)** | Idempotent `POST /api/webhooks/tms` and paginated polling reconciliation |
| Safety & Consent Gates | `backend/app/safety/guardrails.py`, `services/reminders.py` | **Implemented (Phase 3)** | `STOP` opt-out flow, abuse polite close, `no_promise`, off-topic redirect, 1-reminder -> ops escalation |
| Adaptive Intelligence | `backend/app/intelligence/` | **Implemented (Phase 3)** | Dynamic `en`/`hi`/`hinglish`/`ta` detection, 3-gate pipeline (rules -> KB -> PII-masked Gemini), confirmation orchestrator |
| Eval API & Harness | `backend/app/api/eval_routes.py`, `evaluation/run_eval.py` | **Implemented (Phase 3)** | Env-flagged `/api/eval/*` judge endpoints & 300-conversation simulated-TMS harness |
| Ops API & Frontend Console | `backend/app/api/ops_routes.py`, `chat_routes.py`, `frontend/` | **Implemented (Phase 4)** | Real SQL metrics, masked queue, Human Takeover, Voice IVR fallback, live sandbox bootstrapper, Pattern KB & Brand UI, single-origin static SPA serving |
| Cloud Deployment | `render.yaml`, `scripts/render_build.sh`, `backend/app/database.py` | **Implemented (Phase 5)** | Render single-origin free-tier blueprint, LF build script, Supabase port 6543 PgBouncer `prepare_threshold=None` & SSL |

## 3. Proposed Data Flow (Planned)
1. **NDR Ingestion & Outreach:** Polling worker queries TMS (`next_page` pagination) for failed COD shipments and initiates outreach within 30 minutes.
2. **Adaptive 3-Gate Message Processing:**
   - **Safety & Opt-Out Check:** Enforce `STOP` opt-out, mask PII in logs, close abusive threads politely without TMS writes, redirect off-topic queries, and enforce the 1-reminder cap before human escalation.
   - **Gate 1 (Python Rules):** Fast deterministic matching for explicit keywords, slots (`morning`, `afternoon`, `evening`), pincodes, and dates.
   - **Gate 2 (Human-Approved Patterns KB):** Lookup against verified, PII-free multilingual patterns previously approved by operators.
   - **Gate 3 (External AI Fallback):** Invoked only for unfamiliar or ambiguous English/Hindi/Hinglish/Tamil expressions (including Unicode scripts). Strips phone numbers and raw addresses, returns structured JSON validated by Pydantic.
3. **Deterministic Validation & Confirmation Engine:** Python validates `Asia/Kolkata` dates (`today` to `+3 days`, no Sundays), pincodes, and structured local address collection, then requires explicit customer confirmation before any write.
4. **Idempotent TMS Write-Back & Reconciliation:** Deterministic service persists/reuses a single `Idempotency-Key`, sends the TMS update, and polls to reconcile dropped webhooks or lost write responses.

## 4. Safe Pattern Learning Loop (Human-in-the-Loop — Planned)
`Unknown message -> External AI extraction -> Python validation -> PII-free Pattern Candidate -> Human Approval in Ops Console -> Reusable Knowledge Base`
- Automatic blind learning is **prohibited**: candidates enter Gate 2 only after an operator reviews and approves them in the Ops Console, ensuring zero PII leakage and zero policy drift.

## 5. Proposed Database Entities (Planned)
- `shipments`: `awb` (unique), `ndr_id`, `payment_mode`, `reason_code`, `attempt_number`, `preferred_language`, `current_status`, `final_delivery_status`, `last_synced_at`.
- `conversations`: `id`, `shipment_id`, `state`, `channel`, `opted_out`, `reminder_count`, `human_takeover`, `resolved_at`, `created_at`.
- `messages`: `id`, `conversation_id`, `sender` (`customer` | `ai` | `ops`), `redacted_text`, `gate_used`, `detected_intent`, `created_at`.
- `tms_actions`: `id`, `shipment_id`, `action_type`, `idempotency_key` (unique), `request_payload`, `status` (`pending` | `succeeded` | `failed`), `attempts`, `created_at`.
- `pattern_candidates`: `id`, `normalized_pattern`, `language`, `mapped_intent`, `status` (`pending` | `approved` | `rejected`), `approved_by`, `created_at`.
- `escalation_events`: `id`, `conversation_id`, `reason`, `assigned_operator`, `created_at`.

## 6. Separation of Python Deterministic Ownership vs. External AI
- **Python Deterministically Owns:** `Asia/Kolkata` date calculations (`today` to `+3 days`, Sundays prohibited), pincode validation, structured local address collection, explicit customer confirmation state machine, `STOP` opt-out, API retries/backoff, `Idempotency-Key` persistence, approved pattern lookup, template responses, and all TMS writes.
- **External AI (Gemini) Only Handles:** Ambiguous/unfamiliar multilingual intent & slot extraction into strict Pydantic schemas. It never accesses customer phone numbers/addresses and never executes TMS writes.

## 7. Rate Limits, Retries, and Idempotency Strategy (Planned)
- **Configurable Auth:** `TMS_BASE_URL` and Bearer token loaded strictly from `Settings`.
- **Rate Limiter:** Capped at **30 requests/minute per API key**.
- **HTTP 429 & Transient 5xx:** Respect `Retry-After` on 429; use bounded exponential backoff on 5xx/timeouts.
- **Lost Write Responses:** Persist a unique `Idempotency-Key` in `tms_actions` before the first write attempt and reuse it identically across retries so deliveries are never double-booked.
- **Webhook Drop Resilience:** Periodic polling via `next_page` reconciles true delivery status.

## 8. Privacy and Safety Design
- Never send customer phone numbers or raw street addresses to external LLMs; mask PII in prompts and logs.
- Never promise refunds, discounts, or free delivery; never invent payment links (TMS owns payment links).
- Maximum 1 automated reminder before human escalation; polite close without TMS writes on abuse; redirect off-topic queries.

## 9. Proposed Evaluation API Contracts (Planned — Gated by `EVAL_ENABLED`)
Evaluation endpoints are **not implemented in Phase 1**. In a later phase, they will mount only when `EVAL_ENABLED=true`:

### `POST /api/eval/conversations`
- **Input:**
  ```json
  {
    "awb": "string",
    "tms_api_key": "string"
  }
  ```
- **Output:**
  ```json
  {
    "conversation_id": "string",
    "messages": [{"text": "string"}]
  }
  ```

### `POST /api/eval/conversations/{id}/messages`
- **Input:**
  ```json
  {
    "text": "string"
  }
  ```
- **Output:**
  ```json
  {
    "messages": [{"text": "string"}]
  }
  ```

## 10. Deployment Trade-Offs (Planned)
- **Render Single-Origin (Preferred):** FastAPI serves compiled React (`frontend/dist`) alongside `/api/*`, eliminating production CORS complexity and simplifying single-service deployment. Trade-off: frontend and backend deploy as one unit.
- **Supabase PostgreSQL:** Managed persistent Postgres without requiring Docker for local development.
