# ResQFlow AI

AI-powered failed-delivery Cash-on-Delivery (COD) recovery platform for the **India AI Open Round 2 (Forward Deployed Engineer)** challenge.

> **Previous deployment details** (Phase 9 needs independent live verification). Deployed at **[https://resqflow-ai-hk99.onrender.com](https://resqflow-ai-hk99.onrender.com)** (`APP_ENV=production`, `EVAL_ENABLED=true`, Neon PostgreSQL `postgresql+psycopg`, `gemini-3.5-flash-lite`). Integrated with the official TMS sandbox (`https://d2fx6o52qv8n2b.cloudfront.net`). Automated test suites (`pytest`) run against isolated SQLite and mocked HTTP transports so CI/local runs never touch live external services or production records.

## Project Overview & Business Problem
Approximately **18%** of Cash-on-Delivery (COD) shipments fail on the first attempt across 2,000 D2C brands, driving a **31%** pilot Return-to-Origin (RTO) baseline and **INR 150–200** loss per returned shipment. A 40-person operations desk calling manually reaches only ~35% of customers. **ResQFlow AI** automates multilingual WhatsApp-style outreach (English, Devanagari Hindi, Hinglish, and Tamil) via a deterministic safety-first **3-Gate Adaptive Intelligence** architecture, executes consent-gated idempotent TMS updates with lost-response reconciliation, and provides a responsive light/dark Global-Admin Operations Console (`React + Vite + Tailwind`) with Human Takeover and simulated Voice IVR preview.

## Phase 9 · Guided customer controls

Build the frontend and backend together with CONVERSATION_ENGINE_VERSION=v2. Open Explore Demo, then Live Operations and select DEMOAWB00006. Choose an action and continue. Review the proposal before confirming. Go back discards it. Choose Update address and enter the street, landmark, city and six-digit pincode. Review the proposed address before confirming. Address help still requests a human. The demo checks synthetic serviceability and simulates write-back. Select Stop notifications and press the matching button to opt out.

The existing Ops console can still send operator messages. The two official evaluation endpoints keep their text contract. See [guided architecture](ARCHITECTURE.md) for the state and consent rules. AI assistance covered implementation, test design, local verification and documentation for this revision, including the address form, operator retry protection and deployment revision check.

## Text interpretation overview
```text
Customer Turn -> Safety / STOP / Abuse Guard -> Context State Machine
  -> Gate 1: Deterministic Python Rules (IST dates, 6-digit pincode, negation/ambiguity guards)
  -> Gate 2: Human-Approved Cue Pattern KB (allowlisted signatures only)
  -> Gate 3: PII-Free Cue-Only Gemini Fallback -> Pydantic Validation
  -> Explicit Customer Consent -> Idempotent TMS Write-Back (Idempotency-Key + GET Reconcile)
  -> Truthful Multilingual Reply
```
See [`ARCHITECTURE.md`](ARCHITECTURE.md) for Mermaid diagrams, conversation state transitions, ORM tables, concurrency controls, and [`docs/discovery.md`](docs/discovery.md) for the two-page pilot framing and Week-One rollout plan.

## Live Project URL
- **Production Operations Console & Judge API:** `https://resqflow-ai-hk99.onrender.com`
- **Public Health Check:** `https://resqflow-ai-hk99.onrender.com/api/health` (`{"status": "ok", "service": "resqflow-ai"}`)
- **DB Readiness Check:** `https://resqflow-ai-hk99.onrender.com/api/ready` (`SELECT 1`, returns `503` on DB outage)
- **Public Auth Config Status:** `https://resqflow-ai-hk99.onrender.com/api/auth/ops-status`

## Tech Stack
- **Backend:** Python 3.11+ (tested on 3.12/3.14), FastAPI, Pydantic v2, Pydantic Settings, SQLAlchemy 2, psycopg v3, HTTPX, Pytest, Uvicorn
- **Database:** SQLite (zero-config local dev) / Neon PostgreSQL (direct & `-pooler` psycopg v3 with `prepare_threshold=None` and SSL preserved)
- **Frontend:** React 19, TypeScript, Vite 6, Tailwind CSS v3.4.17 (`frontend/dist` served single-origin from FastAPI when built)
- **Deployment Blueprint:** Render Web Service (`render.yaml` + `scripts/render_build.sh`) + Neon PostgreSQL

## Windows Local Setup (PowerShell)
1. Clone the repository and open PowerShell in `resqflow-ai`:
   ```powershell
   git clone https://github.com/priyam242/resqflow-ai.git
   cd resqflow-ai
   ```
2. Create and activate a local Python virtual environment and install backend dependencies:
   ```powershell
   python -m venv .venv
   .\.venv\Scripts\Activate.ps1
   pip install -r backend\requirements.txt
   ```
3. Build the React frontend bundle:
   ```powershell
   Push-Location frontend
   npm install
   npm run build
   Pop-Location
   ```

## Environment Configuration
Copy `.env.example` to `.env` or run `.\.venv\Scripts\python.exe scripts\init_local_env.py` to generate a local `.env` cleanly with randomized `APP_SECRET_KEY` and Operations Console credentials (never echoing or committing secrets):
```powershell
Copy-Item .env.example .env
```
Key rules:
- `TMS_BASE_URL` defaults to `https://d2fx6o52qv8n2b.cloudfront.net` in `.env.example` and `render.yaml`.
- `EVAL_ENABLED` defaults to `false` locally (set `true` on Render for automated judge evaluation). Evaluator endpoints (`/api/eval/*`) remain distinct from Operations auth.
- `OPS_USERNAME` and `OPS_PASSWORD` enforce server-side HTTP Basic authentication on all `/api/ops/*` and `/api/chat/*` endpoints (failing closed with HTTP `503`/`401` when unset or invalid). **Design note:** This is a **global-admin** Operations Console, **not** per-tenant operator isolation.
- `TMS_WEBHOOK_ENABLED` defaults to `false` because the TMS sandbox webhook registration contract does not support HMAC signatures (optional `TMS_WEBHOOK_SECRET` guards `/api/webhooks/tms` when enabled; in `production`, missing `TMS_WEBHOOK_SECRET` or `TMS_API_KEY` fails closed with `503`).
- `BACKGROUND_WORKER_ENABLED` defaults to `false`. When `true` in a single-worker deployment (or via `POST /api/ops/maintenance/run` or the restricted external cron endpoint `POST /api/maintenance/tick`), `scheduler.py` runs bounded NDR polling (`max_pages=4` in scheduled cycles), 1-reminder escalation, and per-tenant pending `STOP` sync retries (resolving each shipment's matching encrypted tenant key or skipping safely if unavailable). An optional `.github/workflows/maintenance_cron.yml` workflow (`timeout-minutes: 12`, read-only permissions) wakes dormant Render Free instances within an explicit `360s` wall-clock deadline (`GET /api/health` bounded `15s` probes + `GET /api/ready` readiness verification) before sending at most one `POST /api/maintenance/tick` using `MAINTENANCE_TRIGGER_TOKEN` (`X-Maintenance-Token` header) + `X-Trigger-Source` (120s request timeout, zero blind POST retries), concurrency group lock, and [`scripts/validate_maintenance_response.py`](scripts/validate_maintenance_response.py) JSON validation without exposing global-admin `OPS_PASSWORD` credentials; permanent CI regression checks live in [`.github/workflows/quality_checks.yml`](.github/workflows/quality_checks.yml). **Important operational limits:** when `BACKGROUND_WORKER_ENABLED=false` (default), when `MAINTENANCE_TRIGGER_TOKEN` is unset, or when a free-tier Render instance is sleeping without external cron triggers, 30-minute outreach and 60-minute reminders are **not** executed automatically. On PgBouncer / Neon transaction-pooled URLs (`-pooler.`, `pgbouncer=true`, `:6543`), session-level `pg_try_advisory_lock` is unsafe across pooled transactions, so `run_maintenance_cycle` fails closed (`skipped_unsafe_transaction_pooler_lock`); enabling autonomous production cron requires both `MAINTENANCE_TRIGGER_TOKEN` and a direct session PostgreSQL connection string (`--workers 1` only).
- **Frontend Build:** `frontend/dist/` is git-ignored and generated during Render deployment by `scripts/render_build.sh` (`npm install && npm run build`), not assumed to exist in Git.
- In `APP_ENV=production`, startup fails closed unless `DATABASE_URL` (PostgreSQL, non-SQLite), a strong non-default `APP_SECRET_KEY`, `OPS_USERNAME`, and `OPS_PASSWORD` are configured.
- Never commit `.env`, `.jsonl` customer datasets, `.db` files, or `.zip` archives.

## How to Run Locally (Single-Origin Full Stack)
```powershell
.\.venv\Scripts\python.exe -m uvicorn app.main:app --app-dir backend --reload
```
Open `http://127.0.0.1:8000` in your browser for the Operations Console, or check health:
```powershell
Invoke-RestMethod -Uri http://127.0.0.1:8000/api/health
```

## How to Run Tests & Local Pilot Evaluation
- **Pytest Suite (no `.env` required):**
  ```powershell
  .\.venv\Scripts\python.exe -m pytest -v
  ```
- **Dataset Profiler (non-PII aggregates only):**
  ```powershell
  .\.venv\Scripts\python.exe scripts\profile_pilot.py "<PATH_TO_PILOT_PACK>" --output docs\dataset_profile.json
  ```
- **300-Conversation Evaluation Harness (Pilot Pack v1.1):**
  Per Pilot Pack v1.1, each sandbox API key receives its own isolated copy of 2,000 NDR events with tenant-specific AWB/NDR ID prefixes and fresh attempt timestamps. Always fetch live shipment/NDR records dynamically via the active sandbox API key (`GET /v1/ndr?awb=...` or paginated `GET /v1/ndr`) without hardcoding sample AWBs.
  ```powershell
  .\.venv\Scripts\python.exe evaluation\run_eval.py --pilot-dir "<PATH_TO_PILOT_V1_1>" --output docs\eval_report.json
  ```

## Secure Judge & Operations Console Access
- **Automated Judge Evaluation (`https://resqflow-ai-hk99.onrender.com/api/eval/*`, `EVAL_ENABLED=true`):** Works independently of Operations login. Judges supply an official sandbox `tms_api_key` (created via `POST https://d2fx6o52qv8n2b.cloudfront.net/v1/sandbox/tenants`) and an `awb` belonging to that key; ResQFlow fetches and isolates every database record and TMS write under that caller's tenant hash (`tms_api_key_hash`).
- **Operations Console UI (`/api/ops/*` and `/api/chat/*`):** Protected by server-side HTTP Basic authentication configured via `OPS_USERNAME` and `OPS_PASSWORD` (`>= 8` chars; fails closed with HTTP `503`/`401`). Real production/global-admin credentials are **never** published in Git or documentation. Reviewers and judges can click **"Explore Demo"** directly on the Login page to inspect the UI in an isolated **Sandbox Demo Mode** powered by `/api/demo/sessions` using the shared V2 `process_turn` conversation engine (in-memory isolated synthetic sessions only; zero `/api/ops/*` or live TMS/Gemini/DB writes). To run locally with your own operator setup, run `.\.venv\Scripts\python.exe scripts\init_local_env.py` to generate a gitignored `.env` from `.env.example`.

## Official Automated Judge Contract (`EVAL_ENABLED=true`)
- `POST /api/eval/conversations`: Request `{"awb": "<string>", "tms_api_key": "<string>"}` -> Response `{"conversation_id": "<string>", "messages": [{"text": "<string>"}]}`. Fetches the tenant-scoped NDR dynamically (`GET /v1/ndr?awb=...`) using the request-supplied `tms_api_key` (never substitutes default `TMS_API_KEY`).
- `POST /api/eval/conversations/{id}/messages`: Request `{"text": "<customer_message>"}` -> Response `{"messages": [{"text": "<string>"}]}`. Executes synchronous validated TMS write-back before returning HTTP `200`.
- **Error Mapping (`/api/eval/*`):** Invalid/malformed `awb` or blank `tms_api_key` -> HTTP `400`; upstream TMS key rejected (`401`/`403`) -> HTTP `401`; AWB not found or belonging to a different tenant (no cross-tenant leakage) -> HTTP `404`; upstream rate-limit/5xx transient errors -> HTTP `503`; upstream TMS timeout -> HTTP `504`.

## Simulated & Live Integration Results (Honest Scope)
- **Offline Pilot Pack v1.1 (`evaluation/run_eval.py`, Mocked TMS):** **`300 / 300 (100.0%)`** outcome accuracy across 9 gold actions and 4 languages (`en`, `hi`, `hinglish`, `ta`), including `11 / 11` invalid-pincode rejections and `0` double-bookings. Actioned intents: `183` (`97` reattempts, `55` address updates, `31` prepaid). **Confirmed physical deliveries (`confirmed_rescued_shipments_count`) = `null` (`N/A`)** and **`cost_per_confirmed_rescued_shipment_inr` = `null` (`N/A`)**; offline results simulate chat intent + mock TMS writes and cannot claim physical delivery completion or under-INR-10 confirmed cost.
- **Additional Independent Synthetic Edge Suite (`backend/tests/test_independent_conversations.py`, Mocked TMS):** **`44 / 44`** multi-turn adversarial cases covering spelling typos, informal Hinglish, mixed scripts, ambiguous/negated confirmations, Sunday & >+3-day guards, unserviceable/invalid pincodes, mind changes, abuse, refund/discount refusals, and STOP suppression (kept strictly separate from the 300-conversation pilot pack).
- **Independent Phase 7B Real-World NLU, Memory & QA Suite (`evaluation/run_phase7b_qa.py`, Offline Mocked TMS):** **`256 / 256 (100.0%)`** scenarios (`160 / 160` multi-turn conversations, `122 / 122` held-out variations, `0` unauthorized TMS writes, `0` duplicate bookings, `0` consecutive clarification repeats).
- **Phase 8 / 8.1 / 8.2B / 8.2C / 8.2D / 8.3 Adversarial, Reviewer & Parity Suites (Isolated SQLite + Mocked TMS):**
  - `resqflow_review.py` (114-case reviewer safety audit): **`114 / 114`** passed
  - `audit82b.py` (40-case dual-adapter opt-out/handoff/consent suite): **`40 / 40`** passed on both adapters
  - `check82c.py` (24-case opt-out info & deferral checks): **`24 / 24`** passed
  - `evaluation/run_phase8_1_architecture_and_safety.py`: **`100 / 100`** 4-adapter parity (`mismatches=0`), **`100 / 100`** holdout, `INVARIANTS_ALL_TRUE=True`
  - `evaluation/run_phase8_2_fresh_holdout.py`: **`115 / 115`** passed (`fails=0`, `proto_and_live_ist=True`)
  - `evaluation/run_phase8_customer_suite.py`: **`225 / 225`** passed (`145/145` unseen, `190` multi-turn, `fails=0`)
  - `evaluation/run_phase8_differential.py`: **`20 / 20`** cross-adapter parity (`mismatches=0`)
  - `evaluation/run_phase8_2b_adversarial_suite.py`: **`311 / 311`** expanded + **`105 / 105`** unseen (`0` fails)
  - `evaluation/run_phase8_2c_discovery_and_validation.py` & `run_phase8_2c_fresh_unseen_100.py`: **`300 / 300`** discovery + **`100 / 100`** fresh unseen (`0` fails); **`104 / 105`** on pre-fix sealed validation (`U82C_105` `"kal subah" -> "no cancel order" -> "yes cancel"` intentionally prompts for explicit return confirmation rather than auto-canceling on ambiguous comma-less phrasing)
  - `evaluation/run_phase8_2d_independent_100.py`: **`104 / 104`** passed (`74` multi-turn, `0` fails, demo parity + outage recovery `true`)
  - `evaluation/run_phase8_3_adversarial_200.py` & `run_phase8_3_fresh_validation.py`: **`198 / 205 (96.59%)`** on untouched frozen adversarial definitions (`0` unauthorized writes) and **`40 / 40 (100.0%)`** on fresh unseen validation (`32` multi-turn, `0` fails)
  - `evaluation/run_phase8_4a_language_suite.py` (Informal/Typo NLU + 60 Seeded Surface Mutations, Isolated SQLite + Mocked TMS): **`246 / 250 (98.4%)`** authored cases, **`50 / 50 (100.0%)`** reserved unseen holdout cases, **`60 / 60 (100.0%)`** deterministic typo/informal mutations (`0` unsafe actions, `mean=2.852 ms`, `p95=4.868 ms` per turn; ablation from `215/250`, `41/50`, `33/60` pre-8.4A baseline)
- **Full Backend Regression (`pytest -v`):** **`542 passed, 2 skipped`** in isolated SQLite + mocked transport mode; both skipped PostgreSQL migration/concurrency integration tests passed **`2 / 2 (8.91s)`** explicitly against local PostgreSQL 18.7 (**`544 / 544`** verified across SQLite + PostgreSQL 18.7). Frontend TypeScript & Vite build (`npm run build`) passed with `0` errors (`1602` modules, `5.50s`).
- **Database Migration & Production Deployment Readiness:** Production startup verifies schema compatibility read-only (`verify_production_schema_compatibility()`, optimized in Phase 8.3 to single-connection PostgreSQL catalog checks + `connect_timeout=10`), so operators must run `.\.venv\Scripts\python.exe -m alembic -c backend/alembic.ini upgrade head` against PostgreSQL when applying schema updates. Neon PostgreSQL is verified at revision `20261224_02` (Phase 8.3 includes zero breaking schema changes).

## Known Limitations & Remaining Constraints
- **Background Worker Default Off (`BACKGROUND_WORKER_ENABLED=false`):** In-process polling/reminders start only when `BACKGROUND_WORKER_ENABLED=true` on a single worker (`--workers 1`); free-tier Render services sleep after inactivity, pausing background loops, so 30-minute SLA / 60-minute reminders require an always-on worker or external cron trigger in production.
- **PgBouncer / Transaction Pooler Advisory Lock Guard:** Session-level `pg_try_advisory_lock` fails closed (`skipped_unsafe_transaction_pooler_lock`) on Neon/PgBouncer `-pooler.` URLs; scheduled worker locks require a direct session connection string or single-worker deployment.
- **Webhook Receiver Default Off (`TMS_WEBHOOK_ENABLED=false`):** Disabled by default because the official sandbox webhook API lacks HMAC signatures; ingestion relies on idempotent polling.
- **Actioned Intents vs. Confirmed Physical Deliveries:** `reattempt`, `address_update`, and `prepaid` represent customer-confirmed TMS actions, not confirmed doorstep COD deliveries (`confirmed_deliveries_count` and `confirmed_cost_per_rescue` remain `N/A`).
- **Global-Admin Console & HTTP Basic UX:** `/api/ops/*` uses shared `OPS_USERNAME`/`OPS_PASSWORD` HTTP Basic auth across ingested tenants; direct browser navigation to API URLs can prompt native Basic Auth while SPA `fetch` uses `credentials: "omit"`.
- **Voice Call Feature (`POST /api/ops/conversations/{id}/voice-call`):** Logs localized IVR script & DTMF options as a simulation preview (`SIMULATED — No Live Telephony Call`); no real outbound telephony provider is connected.
- **Cue-Only External AI Boundary & Process-Local Limiter:** Gate 3 sends strictly 6 allowlisted non-PII cue fields (`0` raw text/PII sent to Gemini); unknown phrasing without recognizable cues falls back safely to clarification. `PerKeyRateLimiter` (30 req/min/key) is process-local. Schema versioning uses Alembic migrations (`backend/alembic/versions/20261224_01` and `20261224_02`), and production startup verifies schema compatibility read-only (`verify_production_schema_compatibility()`) rather than running runtime DDL.

## Render + Neon PostgreSQL Deployment
1. Create a Neon PostgreSQL project and copy the PostgreSQL connection string (direct or `-pooler` endpoint with `sslmode=require`).
2. Push this repository to GitHub and connect it to Render as a Blueprint (`render.yaml`).
3. Set the secret environment variables in the Render dashboard (`sync: false` keys):
   - `DATABASE_URL` = Neon PostgreSQL URI (`postgresql://...?sslmode=require`)
   - `APP_SECRET_KEY` = strong random secret (used to encrypt tenant `tms_api_key` values in DB)
   - `OPS_USERNAME` / `OPS_PASSWORD` = Operations Console credentials (`>= 8` char password)
   - `GEMINI_API_KEY` = optional Gemini API key (`GEMINI_MODEL` selects active model)
4. Render runs `bash scripts/render_build.sh` (pip install + Vite production build) and starts `uvicorn app.main:app --app-dir backend --host 0.0.0.0 --port $PORT` with health check `/api/health`.

## Feature Status Checklist
- [x] **Implemented (Phase 1):** Modular structure, Pydantic Settings zero-credential boot, `GET /api/health`, `scripts/profile_pilot.py`, `docs/discovery.md`, `ARCHITECTURE.md`
- [x] **Implemented (Phase 2):** PII masking & log scrubbing (`safety/pii.py`), SQLAlchemy 2 models (`database.py`, `models/`), IST & pincode validators (`schemas/tms.py`), 30 req/min rate-limited & idempotent `TmsClient`, webhook & polling reconciliation
- [x] **Implemented (Phase 3):** Multi-tenant `(tms_api_key_hash, awb)` isolation, multilingual `en`/`hi`/`hinglish`/`ta` engine, deterministic guardrails, 3-Gate Adaptive Intelligence (`rules_engine.py`, `pattern_kb.py`, PII-masked `llm_fallback.py`, `orchestrator.py`, `reminders.py`), `/api/eval/*` endpoints, `evaluation/run_eval.py`
- [x] **Implemented (Phase 4):** `300/300` mocked offline eval snapshot, PBKDF2-HMAC encrypted restart-safe eval keys (`safety/crypto.py`), `/api/ops/*` + `/api/chat/*` + live sandbox bootstrapper + Voice IVR preview, Light-Mode React Operations Console (`frontend/`), single-origin FastAPI serving
- [x] **Implemented (Phase 5 & Local Repairs):** Provider-neutral Neon PostgreSQL / PgBouncer readiness (`prepare_threshold=None`, `pool_pre_ping=True`, `sslmode=require`), `render.yaml` + strict-LF `scripts/render_build.sh`, auth status gating, human takeover full-action UI, cue-only Gate 2 reuse, and deployment readiness tests
- [x] **Implemented (Phase 6B, 7 & 7B):** Restricted `POST /api/maintenance/tick` (`github_actions_schedule` vs `github_actions_manual` trigger tracking, read-only `/api/health` warmup in workflow) + validated GitHub Actions cron workflow, isolated client-side `"Explore Demo"` mode, `/api/eval/*` `400`/`401`/`404`/`503`/`504` status mapping, client HTTP `429` deduplication/debounce/`Retry-After` cooldown, honest `GET /api/ops/integrations/health` observability (concurrency-safe upserts, `historical_timestamp_unavailable`, independent TMS read/write/reconcile statuses, zero false stale alarms), Hinglish slot/time/midnight/noon/minute/weekday/correction NLU repairs + non-repeating clarify ladder, `"Why this decision?"` trace viewer, and `305/305` passing backend tests (`246/246` Phase 7B QA suite)

## AI Usage Log
| Phase | Date | AI Assistance Used | Scope & Verification |
| :--- | :--- | :--- | :--- |
| Phase 1 | 2026-12-21 | AI coding assistant | Created initial directory structure, Pydantic Settings config, `GET /api/health`, `scripts/profile_pilot.py`, tests, `docs/discovery.md`, `README.md`, and `ARCHITECTURE.md`. Verified via `pytest`, Uvicorn/TestClient check, `git check-ignore`, and synthetic non-PII profiling tests. |
| Phase 2 | 2026-12-21 | AI coding assistant | Implemented PII masking (`safety/pii.py`), SQLAlchemy 2 engine & ORM models (`database.py`, `models/`), Pydantic v2 TMS contracts & IST/pincode validators (`schemas/tms.py`), 30 req/min rate-limited & idempotent async TMS client (`tms/`), and NDR webhook/polling ingestion (`services/ndr_ingestion.py`, `api/webhooks.py`). Verified via `httpx.MockTransport` + in-memory SQLite tests. |
| Phase 3 | 2026-12-21 | AI coding assistant | Implemented multi-tenant `(tms_api_key_hash, awb)` isolation, multilingual `en`/`hi`/`hinglish`/`ta` engine (`language.py`, `templates.py`), safety guardrails (`guardrails.py`), 3-Gate Adaptive Intelligence (`rules_engine.py`, `pattern_kb.py`, PII-masked `llm_fallback.py`, `orchestrator.py`, `reminders.py`), `/api/eval/*` endpoints (`eval_routes.py`), and `evaluation/run_eval.py`. Verified via mocked pytest tests. |
| Phase 4 | 2026-12-21 | AI coding assistant | Ran offline 300-conversation eval and fixed Tamil virama (`\u0BCD`) boundary regex to reach `100.0%` mocked outcome accuracy (`300/300`, `60.85%` rule / `39.15%` template), added stdlib PBKDF2-HMAC encrypted `tms_api_key` storage (`safety/crypto.py`), built `/api/ops/*` + `/api/chat/*` + React/TypeScript/Tailwind Ops Console (`frontend/`), and wired single-origin FastAPI static serving. |
| Phase 5 & 5B | 2026-12-23 | AI coding assistant | Redesigned frontend into modular React/TypeScript/Tailwind enterprise UI (`Overview`, `Live Operations`, `AI Intelligence`, `Knowledge Base`, `Brand Policies`, `Evaluation Lab`, `System Health`), added Light/Dark/System themes, mobile drawer/composer fixes, `credentials: "omit"` auth fix, metric reconciliation, Playwright same-AWB & responsive verification, and Render deployment verification. |
| Phase 6 | 2026-12-23 | AI coding assistant | Added 44-conversation independent edge-case suite (`test_independent_conversations.py`), generalized Tamil prepaid matching, multi-word confirmation patterns, address-intent handling, and controlled-clock reminder timestamping; verified official sandbox judge endpoints, Neon PostgreSQL reconciliation, live Gemini + Gate 2 reuse, fault-injection resilience, secret scans, and submission docs. |
| Phase 6B | 2026-12-24 | AI coding assistant | Resolved remaining submission blockers: added restricted `POST /api/maintenance/tick` (`X-Maintenance-Token`) + optional GitHub Actions 15-minute cron workflow, isolated client-side `"Explore Demo"` sandbox mode (`demoData.ts`) on login screen, accurate `/api/eval/*` HTTP error classification (`400`/`401`/`404`/`503`/`504`) with `TmsTimeoutError` distinction, and regression/Playwright verification. |
| Phase 7 | 2026-12-24 | AI coding assistant | Added HTTP 429 GET deduplication/search debouncing/Retry-After cooldown (`api.ts`, `App.tsx`, `LoginPage.tsx`), `GET /api/ops/integrations/health` real runtime observability (`telemetry.py`, `SystemHealthPage.tsx`), Business Impact cohort metrics & SVG charts (`OverviewPage.tsx`, `AnalyticsCharts.tsx`), `"Why this decision?"` trace explanations (`ChatThread.tsx`), batched 2,000-row queue loading (`ops_routes.py`, `ShipmentQueue.tsx`), and strict GitHub Actions cron validation (`validate_maintenance_response.py`). |
| Phase 7B | 2026-12-24 | AI coding assistant | Fixed inaccurate integration health classification (`telemetry.py`, `SystemHealthPage.tsx`), added atomic PostgreSQL/SQLite telemetry upserts and `github_actions_schedule` vs `github_actions_manual` trigger source separation (`maintenance_routes.py`, `maintenance_cron.yml`), fixed Hinglish slot/time/weekday/memory NLU defects (`language.py`, `rules_engine.py`, `confirmation.py`, `templates.py`, `orchestrator.py`), added 20 telemetry regression tests + independent 215-scenario QA suite (`test_phase7b_telemetry.py`, `test_phase7b_nlu_and_qa.py`, `evaluation/run_phase7b_qa.py`), and verified via `302/302` pytest tests, `tsc`/`vite build`, and Playwright screenshots. |
| Phase 8–8.2C | 2026-12-25 | AI coding assistant | Implemented unified V2 `process_turn()` core, versioned proposals, outbox leases, isolated `/api/demo/sessions` backend, Alembic migrations (`20261224_01` & `20261224_02`), Render cron 12-retry warmup, repaired object refusals/communication-consent/false-opt-out/multilingual human handoff across `guardrails.py`/`confirmation.py`/`rules_engine.py`/`pii.py`, restored `.env.example` clean-install packaging, added `pytest-asyncio` dependency, and verified `447 passed, 2 skipped` backend tests + `tsc`/`vite build` + `300` discovery & `100` fresh unseen validation scenarios. |
| Phase 8.2D–8.3A | 2026-12-25 | AI coding assistant | Hardened KB deduplication/toggle & Brand policy guards (`381cf55`); diagnosed Render cron Run `51817379835` cold-start failure and added `GET /api/ready`, single-connection PG schema checks + `connect_timeout=10`, and 18-step exponential backoff cron warmup; fixed proposal deferral across all action types (`processor.py`), Tamil `மெசேஜ்`/virama boundaries (`guardrails.py`, `rules_engine.py`), incomplete address-only pincode inputs, and Hindi/Hinglish/EN confirmation & deferral phrases; fixed flex-locked anchored sidebar, viewport-contained mobile/laptop chat composer, IME composition guard, Demo reload persistence, and delayed-reply race guard across `AppShell.tsx`/`LiveOperationsPage.tsx`/`ChatThread.tsx`/`App.tsx`; verified via `536` mocked + `2` live PG 18.7 backend tests, `tsc -b && vite build`, Chrome DevTools responsive audit (`1920x1080` down to `360x800`), `198/205` frozen adversarial & `40/40` fresh unseen scenarios. |
| Phase 8.4A | 2026-12-26 | AI coding assistant | Added entity/negation-preserving normalization (`normalization.py`) + structural semantic interpreter (`semantic_interpreter.py`) + targeted clarification templates across `en`/`hi`/`hinglish`/`ta`, expanding privacy-safe Gemini cues (`pii.py`) without ever leaking raw text; persisted upstream `http_status` on `RETRYABLE_FAILURE` (`tms/client.py`, `orchestrator.py`) and clarified Human Mode vs Verified TMS Action semantics (`ChatThread.tsx`, `ShipmentIntelligence.tsx`); fixed `maintenance_cron.yml` wall-clock timeout budget (`12m`, `360s` warmup + `/api/ready`) and added permanent CI workflow `.github/workflows/quality_checks.yml`; verified via `542` mocked + `2` live PG 18.7 backend tests, `MAIN 246/250`, `UNSEEN 50/50`, `MUTATION 60/60`, `DISCOVERY 300/300`, `tsc -b && vite build`, and isolated Chrome DevTools E2E tests (`Cases A–G`). |
| Submission checks | 2026-12-26 | Codex | Added the guided address form, fixed text city extraction and refusal scope, ran browser, CI, official sandbox and offline pilot checks. |

### Maintenance recovery (27 Dec 2026)

With one worker, BACKGROUND_WORKER_ENABLED=true and a configured maintenance token, the app checks once after at most 60 seconds and then on BACKGROUND_POLL_INTERVAL_SECONDS. It runs the normal locked maintenance cycle only when no success is recorded in the last 15 minutes. This uses the same bounded NDR poll, reminders and opt-out reconciliation. It does not replay missed time slots. The source is internal_worker. On sleeping instances this fallback resumes only when the app wakes.

A transient preflight failure can move the scheduled job to one fresh GitHub runner. Only an explicit pre-POST retry signal allows that second job. A failed or ambiguous maintenance POST fails the run without replay. Check GitHub run history separately from the latest database heartbeat.

AI usage log, 27 Dec 2026. Codex added preflight recovery, worker freshness checks and regression tests.

### Chat language
Fresh guided chats require a language before customer actions appear. Resolved chats show a read-only outcome. In Live Operations or Explore Demo, select English, हिन्दी, Hinglish or தமிழ் in the chat header. The customer choices and form change immediately. The next valid customer choice saves that language for this conversation and the agent replies in it. Changing the selection alone never confirms a proposal or writes to the TMS. Existing messages and operator-entered text stay in their original language.

AI usage log, 27 Dec 2026. Codex tested scoped sandbox read-back, duplicate guards and per-conversation language switching.

27 Dec 2026. Codex added the first-reply language step and read-only resolved view. GitHub maintenance requests minutes 07, 22, 37 and 52 UTC each hour. Repeated health-check 502s can move preflight to a second runner after two minutes. Only one maintenance POST is allowed per workflow run.
