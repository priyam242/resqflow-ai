# ResQFlow AI — Architecture Specification

> **Pilot Pack v1.1 & Live Status Note:** Each sandbox `tms_api_key` receives its own copy of 2,000 NDR events with a tenant-specific AWB/NDR ID prefix and fresh attempt timestamps. `ResQFlow AI` never hardcodes sample AWBs/NDR prefixes, always scopes DB records and idempotency keys by `tms_api_key_hash`, uses targeted `GET /v1/ndr?awb={awb}` in `/api/eval/conversations`, and paginates `GET /v1/ndr` up to `next_page is None`. Live Render production (`https://resqflow-ai-hk99.onrender.com`) runs Neon PostgreSQL (`postgresql+psycopg`). Scheduled reattempts/actions represent customer-confirmed intents, **not** confirmed physical deliveries (`confirmed_deliveries_count` and `cost_per_confirmed_rescued_shipment_inr` remain `null` until downstream delivery confirmation exists). See `README.md` for security, scheduling, and concurrency boundaries.

## Phase 9 · Guided customer actions

The existing Live Operations customer simulator and Explore Demo use dropdowns and explicit buttons. There is no separate consumer site. Operator replies remain independent. The diagram in section 1 describes text interpretation for the evaluation and compatibility routes.

```mermaid
flowchart TD
  UI[Customer dropdown] --> Validate[Check fields, revision and ownership]
  Validate -->|Conflict| Refresh[Refresh before resubmitting]
  Validate -->|Valid| Engine[Shared V2 conversation engine]
  Eval[Evaluation text] --> NLU[Multilingual interpretation]
  NLU --> Engine
  Engine -->|STOP| Opt[Suppress outreach]
  Engine -->|Address help or agent| Human[Human takeover]
  Engine -->|New proposal| Review[Review details]
  Review -->|Accept or decline| Validate
  Engine -->|Confirmed and permitted| Write[Idempotent transport adapter]
  Write --> Status[Receipt or reconciliation]
  Status --> Ops[Timeline and ops console]
```

The demo and authenticated customer-reply endpoints accept a selection object. The UI sends the current state_version as revision. An example first turn is `{"selection":{"revision":4,"choice":"return"}}`. After reviewing the returned proposal, a separate click sends `{"selection":{"revision":5,"choice":"accept","target":"rto"}}` if the returned version is 5. Demo requests also include conversation_id. Never predict the next version. Decline clears the proposal. Re-read after a conflict. A timeout requires checking the current outcome before retrying.

A schedule requires an ISO day in the next three calendar days in India, excluding Sunday, and morning, afternoon or evening. Prepaid, RTO and schedule go through the same policy and consent checks as the text flow. STOP stays available during takeover. The server maps selections into existing intents without keyword matching or a model call. No migration is needed. A PostgreSQL row lock or demo session lock protects validation. Demo writes are synthetic. The external adapter still handles uncertain outcomes.

Update address sends a nested address object containing line1, landmark, city and pincode. The engine checks serviceability and stages an address_update proposal for explicit confirmation. A selection without address fields retains the separate agent-help behavior. Never infer an address or mark the correction successful from that click. The evaluation path still accepts text for address and pincode tests.

## 1. Adaptive Intelligence Pipeline (Implemented)

```mermaid
flowchart TD
    Msg["CUSTOMER MESSAGE (EN / HI / Hinglish / TA)"] --> Safety["Safety & Opt-Out Check (STOP immediate local persist / Abuse / No-Promise / Off-Topic)"]
    Safety --> Ctx["Conversation Context Loader (Takeover / State / Language)"]
    Ctx --> G1["Gate 1: Deterministic Python Rules (Match?)"]
    G1 -->|"Yes"| Val["Deterministic Python Validation (IST Dates / Pincode / Required Slots)"]
    G1 -->|"No"| G2["Gate 2: Human-Approved Structured Cue Patterns KB (Match?)"]
    G2 -->|"Yes"| Val
    G2 -->|"No"| Priv["Fail-Closed Privacy & Cue Extractor"]
    Priv -->|"No Safe Cues / Blocked"| Clarify["Safe Clarification Template (0 AI calls)"]
    Priv -->|"Allowlisted Cues Only"| G3["Gate 3: External AI Fallback (Gemini -> ExtractedIntentSchema JSON)"]
    G3 --> Val
    G3 -->|"Generalized Cue Candidate"| Learn["Human Review (Approve/Reject) in Ops Console -> Gate 2 KB"]
    Val --> Confirm["Explicit Customer Confirmation Engine (STOP bypasses)"]
    Confirm -->|"Confirmed"| TMS["Idempotent TMS Write-Back (Bearer + Idempotency-Key)"]
    TMS -->|"Confirmed"| Resp["Truthful Multilingual Final Response"]
    TMS -->|"Permanent 4xx / Transient Unknown"| Handoff["Truthful Escalation / Unverified-Outcome Handoff to Human Ops"]
    TMS --> DB["PostgreSQL / SQLite (SQLAlchemy 2)"]
```

## 2. Conversation State Machine

```mermaid
stateDiagram-v2
    [*] --> awaiting_reply: Initial multilingual outreach sent
    awaiting_reply --> awaiting_pincode: Address update missing/invalid pincode
    awaiting_pincode --> awaiting_confirmation: Valid serviceable 6-digit pincode captured
    awaiting_reply --> awaiting_slot: Valid IST date extracted, slot missing
    awaiting_slot --> awaiting_confirmation: Valid slot captured
    awaiting_reply --> awaiting_confirmation: Valid reattempt / address / prepaid / rto matched
    awaiting_confirmation --> resolved: Explicit consent + TMS write succeeded / reconciled
    awaiting_confirmation --> awaiting_reply: Negative / mind-change / new option requested
    awaiting_confirmation --> human_active: Transient or permanent TMS error (safe escalation)
    awaiting_reply --> human_active: Human requested or abuse detected (escalated_abuse)
    awaiting_reply --> escalated_no_reply: 1 reminder sent + timeout (resolved_outcome=no_reply)
    awaiting_reply --> resolved: STOP received (local opt_out immediate; TMS retried if down)
    awaiting_confirmation --> resolved: STOP received (overrides pending action)
```

## 3. Implemented Components & Ownership

| Component | Path | Status | Responsibility |
| :--- | :--- | :--- | :--- |
| FastAPI App & Health | `backend/app/main.py`, `backend/app/api/health.py` | **Implemented (Phase 1 / 8.3)** | App factory, CORS setup, fast DB-free `GET /api/health` (`{"status": "ok", "service": "resqflow-ai"}`), and DB-checked `GET /api/ready` (`503` on outage) |
| Settings Config | `backend/app/config.py` | **Implemented (Phase 1)** | Pydantic Settings with safe defaults and `repr=False` on secret fields |
| Dataset Profiler | `scripts/profile_pilot.py` | **Implemented (Phase 1)** | Streaming non-PII JSONL aggregate profiler for local pilot packs |
| PII Masking & Safe Logging | `backend/app/safety/pii.py` | **Implemented (Phase 2)** | Phone/name/address/Bearer token masking and automatic log scrubbing filter |
| Database & ORM Models | `backend/app/database.py`, `backend/app/models/` | **Implemented (Phase 2)** | SQLAlchemy 2 engine (PostgreSQL / SQLite) and 8 ORM tables incl. `TmsIdempotencyRecord` & `ApprovedPattern` |
| TMS Schemas & Validators | `backend/app/schemas/tms.py` | **Implemented (Phase 2)** | Pydantic v2 payloads + deterministic IST (`Asia/Kolkata`) date & 6-digit pincode rules |
| TMS Client & Limiter | `backend/app/tms/client.py`, `rate_limiter.py` | **Implemented (Phase 2)** | 30 req/min/key limiter, `Retry-After` & backoff, pincode check, persisted `Idempotency-Key` & lost-response reconciliation |
| NDR Ingestion & Webhook | `backend/app/services/ndr_ingestion.py`, `api/webhooks.py` | **Implemented (Phase 2)** | Idempotent `POST /api/webhooks/tms` and paginated polling reconciliation |
| Safety & Consent Gates | `backend/app/safety/guardrails.py`, `services/reminders.py` | **Implemented (Phase 3)** | `STOP` opt-out flow, abuse polite close, `no_promise`, off-topic redirect, 1-reminder -> ops escalation |
| Adaptive Intelligence | `backend/app/intelligence/` | **Implemented (Phase 3 / 8.4A)** | Entity/negation-preserving normalizer (`normalization.py`), semantic interpreter (`semantic_interpreter.py`), dynamic `en`/`hi`/`hinglish`/`ta` detection, 3-gate pipeline (rules -> KB -> PII-free cue-only Gemini), confirmation orchestrator |
| Eval API & Harness | `backend/app/api/eval_routes.py`, `evaluation/run_eval.py` | **Implemented (Phase 3)** | Env-flagged `/api/eval/*` judge endpoints & 300-conversation simulated-TMS harness |
| Ops API & Frontend Console | `backend/app/api/ops_routes.py`, `chat_routes.py`, `frontend/` | **Implemented (Phase 4)** | Real SQL metrics, masked queue, Human Takeover, Voice IVR fallback, live sandbox bootstrapper, Pattern KB & Brand UI, single-origin static SPA serving |
| Cloud Deployment | `render.yaml`, `scripts/render_build.sh`, `backend/app/database.py` | **Implemented (Local Config)** | Render single-origin blueprint, LF build script, Neon PostgreSQL direct & pooled (`prepare_threshold=None` & SSL) readiness |

## 4. Runtime Data Flow, Polling & Reminder Lifecycle
1. **NDR Ingestion & Outreach:** Manual sandbox bootstrap (`POST /api/ops/sandbox/bootstrap`), `/api/eval/conversations` (`GET /v1/ndr?awb=...`), or scheduled background polling (`run_maintenance_cycle` -> `poll_and_reconcile_ndrs(..., auto_outreach=True)` when `BACKGROUND_WORKER_ENABLED=true`) ingests NDRs and sends at most **1** initial localized outreach message per non-opted-out shipment (repeated polls never spawn duplicate conversations).
2. **Reminder & Escalation Lifecycle (`services/reminders.py`):** After `REMINDER_DELAY_MINUTES` (default `60`) of inactivity with no customer reply, STOP, RTO, or human takeover, `process_no_reply_reminders()` sends **at most 1 polite reminder** (`reminder_sent=True`). A second inactivity window with no reply escalates cleanly to `state="escalated_no_reply"`, `assigned_mode="human"`, `resolved_outcome="no_reply"`, leaving `resolved_at=None`.
3. **Adaptive 3-Gate Message Processing:**
   - **Human Takeover & Opted-Out Short-Circuit:** Opted-out threads and `assigned_mode == "human"` conversations suppress automated replies.
   - **Safety & Opt-Out Check (`guardrails.py`):** Abuse triggers polite closure + human escalation; off-topic and discount/refund requests trigger deterministic guardrail replies with zero TMS writes. **`STOP` Exception:** Immediately commits `shipment.opted_out = True` and suppresses future messages/reminders *before* calling TMS `POST /v1/shipments/{awb}/opt-out`; if TMS fails, local suppression remains active and status stays `opted_out_sync_pending`.
   - **Normalizer & Semantic Interpreter (`normalization.py`, `semantic_interpreter.py`):** Runs bounded typo/Hinglish contraction normalization (`normalize_customer_text()`) while strictly protecting AWBs, pincodes, times, negations, and homographs, then extracts structured speech act / referenced object / targeted clarification cues (`clarify_targeted()`) before generic fallbacks.
   - **Gate 1 (`rules_engine.py`):** Deterministic multilingual extraction for slots (`morning`/`afternoon`/`evening`), 12h/24h/Devanagari time hints (with exact-time disclaimer and elapsed-today rejection), IST dates & weekday overrides (`mon`..`sun`), invalid calendar rejection (`31 Feb`), pincodes, structured addresses, RTO, prepaid, negation/ambiguity guards (`shampoo`/`Sam`/`pata nahi` boundary-safe), and neutral-token language continuity.
   - **Gate 2 (`pattern_kb.py`):** Queries only active `ApprovedPattern` rows (`is_active=True`, never unapproved candidates). Uses the same `CuePatternSpec` (`cue_tags`, `has_negation`, `has_uncertainty`, `allowed_states`, relative `day_offset` 0..3 + `slot`) as candidate learning, resolving `day_offset` dynamically against `Asia/Kolkata` `today_ist`. **Compatibility decision:** Legacy literal-text patterns and malformed/stale calendar-date rows are safely skipped at runtime without guessing.
   - **Gate 3 (`llm_fallback.py` + `pii.py`):** Runs only when Gate 1 and Gate 2 return no match AND `build_allowlisted_llm_representation()` produces safe cues. **Cue-Only AI Limitation:** Raw customer text, names, addresses, phone numbers, AWBs, and history are never sent to Gemini—only a 6-field allowlisted JSON cue object (`language`, `ndr_reason_code`, `conversation_state`, `cue_tags`, `has_negation`, `has_uncertainty`). Messages lacking recognizable cues fall back safely to clarification (`insufficient_safe_cues_for_llm`) without calling Gemini; thus Gemini cannot understand novel idioms outside the cue taxonomy. Output is validated against `ExtractedIntentSchema`, guarded against negation/uncertainty polarity flips, and checked against `MIN_LLM_CONFIDENCE = 0.70` (a schema-bounded gate heuristic, **not** a calibrated probability of correctness).
3. **Validation, Confirmation & TMS Failure Handling:** Required slots are validated before execution; missing/malformed slots reset pending state and clarify instead of raising `KeyError`. Inside `_execute_confirmed_action()` and pincode checks, TMS errors do not bubble as HTTP 500s or report false confirmation:
   - `TmsPermanentError` (4xx) escalates to `human_active` without resolving the thread and informs the customer of a system issue.
   - `TmsTransientError` (exhausted retries/timeouts with no verified `GET` reconciliation) leaves `TmsIdempotencyRecord.status == "pending"` (`execution_state` = `RETRYABLE_FAILURE` or `UNKNOWN_OUTCOME`, persisting upstream `http_status` when HTTP `429`/`5xx` occurred), preserves `pending_action`, records an `*_tms_outcome_unknown` timeline event, escalates to `human_active`, and truthfully tells the customer the write outcome could not be verified yet. The Ops UI explicitly distinguishes unverified TMS writes from regular Human Mode replies (`Message only (no TMS write)` vs `Verified TMS Action`).

## 5. Safe Pattern Learning Loop (Human-in-the-Loop)
`Unknown cue-bearing message -> Cue-only Gemini extraction -> Python validation & relative-slot extraction -> Generalized PII-free PatternCandidate (status="pending_approval") -> Explicit Human Approval/Rejection in Ops Console -> Active ApprovedPattern KB`
- Candidates are **never** auto-approved or used before approval. Only `pending_approval` candidates can be approved or rejected (`HTTP 409` otherwise).
- Direct pattern creation (`POST /api/ops/patterns` and the Ops UI form) accepts only allowlisted `cue_tags`, `language`, `intent`, and relative slots (`day_offset` 0..3 + `slot` for reattempt), rejecting raw customer text and incomplete slots with `HTTP 422`. Regex scrubbing is defense-in-depth and does not guarantee removal of all unstructured PII, which is why raw text entry is disallowed.

## 6. Implemented Database Entities (ORM Tables in `backend/app/models/`)
- `shipments`: Tenant-scoped (`UniqueConstraint("tms_api_key_hash", "awb")`), `ndr_id`, `payment_mode`, `reason_code`, `preferred_language`, `status`, `opted_out`.
- `conversations`: `id`, `shipment_id`, `awb`, `tms_api_key_hash`, `state`, `assigned_mode`, `pending_action`, `pending_payload_json`, `resolved_outcome`, `reminder_sent`, `encrypted_tms_key`, `llm_calls_count`, `estimated_cost_inr`, `resolved_at`.
- `messages`: `id`, `conversation_id`, `sender`, `text`, `intent_detected`, `resolution_source`.
- `shipment_timeline_events`: Chronological non-PII audit trail.
- `tms_idempotency_records`: `logical_action_key` (unique), `idempotency_key`, `awb`, `action_type`, `status` (`pending` | `succeeded` | `reconciled` | `failed_permanent`), `attempt_count`.
- `approved_patterns` & `pattern_candidates`: Cue-only signatures and `CuePatternSpec` JSON; `status` (`pending_approval` | `approved` | `rejected`), `reviewed_by`, `usage_count`.
- `brand_configs`: Per-brand `tone`, `allowed_actions_json`, `languages_json`.

## 7. Separation of Python Deterministic Ownership vs. External AI
- **Python Deterministically Owns:** `Asia/Kolkata` date calculations (`today` to `+3 days`, Sundays prohibited), pincode validation, structured local address collection, explicit customer confirmation state machine, `STOP` opt-out, API retries/backoff, `Idempotency-Key` persistence, approved cue-pattern lookup, template responses, and all TMS writes.
- **External AI (Gemini) Only Handles:** Disambiguating allowlisted cue tags + context/polarity metadata into `ExtractedIntentSchema` JSON. It never sees raw customer messages/PII and never executes TMS writes.

## 8. Rate Limits, Retries, and Idempotency Strategy
- **Explicit Configuration:** `TMS_BASE_URL` and Bearer token must be explicitly configured; `/api/eval/*`, `/api/ops/*`, and `/api/chat/*` fail closed (`HTTP 503`) with zero outbound calls when `TMS_BASE_URL` is blank.
- **Rate Limiter:** Process-local cap at **30 requests/minute per API key** (`rate_limiter.py`); multi-worker coordination is not shared across separate OS processes.
- **HTTP 429 & Transient 5xx/Timeouts:** Respect `Retry-After` on 429; check `GET /v1/shipments/{awb}` reconciliation on timeout/5xx before retrying. Ambiguous/mismatched `GET` responses remain unknown (never claimed applied or definitively unapplied) and retry up to `max_attempts=4` using the persisted `Idempotency-Key`. Server-side deduplication across real dropped responses on live TMS and `SELECT ... FOR UPDATE` concurrency under live PostgreSQL remain **unverified** (mocked/SQLite tests only verify in-process `asyncio.Lock` and SQLite state transitions).

## 9. Privacy and Safety Design
- Never send customer phone numbers, raw street addresses, names, or free-form customer text to external LLMs; mask PII in API responses and logs.
- Never promise refunds, discounts, or free delivery; never invent payment links (TMS owns payment links).
- Maximum 1 automated reminder before human escalation (`process_no_reply_reminders`); polite close without TMS writes on abuse; redirect off-topic queries.

## 10. Evaluation API Contracts (Implemented — Gated by `EVAL_ENABLED`)
Mounted in `backend/app/api/eval_routes.py` (`HTTP 404` when `EVAL_ENABLED=false`; `HTTP 503` when `TMS_BASE_URL` is blank). Semantic error mapping preserves tenant isolation (`400` malformed `awb`/blank key, `401` upstream TMS key rejected, `404` unknown or cross-tenant AWB, `503` upstream transient/`429`, `504` upstream timeout):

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

## 11. Deployment Trade-Offs & Scaling Limitations
- **Render Single-Origin (Preferred):** FastAPI serves compiled React (`frontend/dist`) alongside `/api/*`, eliminating production CORS complexity and simplifying single-service deployment. Trade-off: frontend and backend deploy as one unit.
- **Neon PostgreSQL:** Managed serverless PostgreSQL (direct and pooled PgBouncer URLs) without requiring Docker for local SQLite development.
- **Scaling & Operational Limitations:**
  - `PerKeyRateLimiter` (30 req/min/key) and `_INFLIGHT_WRITE_LOCKS` operate per-process; Render web deployments run `--workers 1` cleanly, whereas horizontal scaling across workers requires external rate-limit state (PostgreSQL `SELECT ... FOR UPDATE` protects DB writes, and `pg_try_advisory_lock` serializes maintenance jobs on direct PostgreSQL URLs, failing closed on `-pooler.` URLs).
  - Schema versioning uses Alembic migrations (`backend/alembic/versions/20261224_01` and `20261224_02`), and production startup runs read-only compatibility checks (`verify_production_schema_compatibility()` with `connect_timeout=10` and single-connection SQLAlchemy queries) rather than implicit runtime DDL.
  - Render free-tier web instances sleep after inactivity, pausing in-process background polling until traffic wakes the dyno (`BACKGROUND_WORKER_ENABLED=false` safely by default). An optional external cron workflow (`.github/workflows/maintenance_cron.yml`, `timeout-minutes: 12`, read-only permissions) wakes Render within an explicit `360s` wall-clock warmup deadline (`GET /api/health` bounded `15s` probes + `GET /api/ready` readiness verification) and sends at most one `POST /api/maintenance/tick` with `X-Maintenance-Token` (`MAINTENANCE_TRIGGER_TOKEN`) and `X-Trigger-Source` (120s timeout, JSON validated via `scripts/validate_maintenance_response.py`, no blind POST retries, no global-admin credentials), provided the database URL uses a direct session connection string instead of a `-pooler.` URL. Permanent CI regression checks (`pytest`, Postgres 16 container migrations + concurrency, and `tsc -b && vite build`) live in `.github/workflows/quality_checks.yml`.
  - Real integration observability (`GET /api/ops/integrations/health`, backed by read-only DB latency probe + additive `integration_health_records` telemetry) separates database, Gemini AI, TMS read/write/reconcile, and external scheduler status (`configured_unverified` vs `recently_successful` vs `stale_evidence` > 24h), preventing false green badges from API key presence alone.
  - Client resilience (`frontend/src/api.ts` + `App.tsx`) deduplicates in-flight `GET` calls, debounces queue searches (`300ms`), respects `Retry-After` on HTTP `429`, preserves authenticated dashboard state on transient errors, and renders persisted structured `"Why this decision?"` trace metadata (`ai_decision_trace`) without schema changes.
