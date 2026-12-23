# ResQFlow AI

AI-powered failed-delivery Cash-on-Delivery (COD) recovery platform for the **India AI Open Round 2 (Forward Deployed Engineer)** challenge.

> **Current Stage:** Verified across **Neon PostgreSQL (Phase 2)**, **Live Gemini 3.5 Flash-Lite + Official TMS Sandbox + Pilot Pack v1.1 (Phase 3)**, and **Clean Release Preparation (Phase 4A)**. **Cloud Render deployment (`APP_ENV=production`)** remains unverified until deployed. Automated test runs (`pytest`) use isolated SQLite and mocked transports so tests never touch live external services.

## Project Overview & Business Problem
Approximately **18%** of Cash-on-Delivery (COD) shipments fail on the first attempt across 2,000 D2C brands, driving a **31%** pilot Return-to-Origin (RTO) baseline and **INR 150–200** loss per returned shipment. A 40-person operations desk calling manually reaches only ~35% of customers. **ResQFlow AI** automates multilingual WhatsApp-style outreach (English, Devanagari Hindi, Hinglish, and Tamil) within a <30-minute target window via a deterministic safety-first **3-Gate Adaptive Intelligence** pipeline, executes idempotent TMS updates with lost-response reconciliation, and provides a light-mode Global-Admin Operations Console with Human Takeover and Voice IVR fallback.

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
- `BACKGROUND_WORKER_ENABLED` defaults to `false`. When `true` in a single-worker deployment (or via `POST /api/ops/maintenance/run`), `scheduler.py` runs NDR polling (for configured `TMS_API_KEY`), 1-reminder escalation, and per-tenant pending `STOP` sync retries (resolving each shipment's matching encrypted tenant key or skipping safely if unavailable). **Important operational limits:** when `BACKGROUND_WORKER_ENABLED=false` or when a free-tier Render instance is sleeping, 30-minute outreach and 60-minute reminders are **not** guaranteed. On PgBouncer / Neon transaction-pooled URLs (`-pooler.`, `pgbouncer=true`, `:6543`), session-level `pg_try_advisory_lock` is unsafe across pooled transactions, so `run_maintenance_cycle` fails closed (`skipped_unsafe_transaction_pooler_lock`); multi-worker SQLite is also unsupported (`--workers 1` only).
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

## Secure Demo & Operations Console Access
- Operations Console routes (`/api/ops/*` and `/api/chat/*`) require HTTP Basic authentication configured via server environment variables `OPS_USERNAME` and `OPS_PASSWORD` (`>= 8` chars; fails closed HTTP `503` if unset).
- Never publish or commit admin passwords. Locally, run `.\.venv\Scripts\python.exe scripts\init_local_env.py` to generate a gitignored `.env` with hidden password entry and a randomized `APP_SECRET_KEY`. On Render, configure secrets directly in the Render Environment dashboard.

## Official Automated Judge Contract (`EVAL_ENABLED=true`)
- `POST /api/eval/conversations`: Request `{"awb": "<string>", "tms_api_key": "<string>"}` -> Response `{"conversation_id": "<string>", "messages": [{"text": "<string>"}]}`. Fetches the tenant-scoped NDR dynamically (`GET /v1/ndr?awb=...`) using the request-supplied `tms_api_key` (never substitutes default `TMS_API_KEY`).
- `POST /api/eval/conversations/{id}/messages`: Request `{"text": "<customer_message>"}` -> Response `{"messages": [{"text": "<string>"}]}`. Executes synchronous validated TMS write-back before returning HTTP `200`.

## Simulated & Live Integration Results (Honest Scope)
- **Offline Pilot Pack v1.1 (`evaluation/run_eval.py`, Mocked TMS):** **`300 / 300 (100.0%)`** outcome & field accuracy across all 9 gold actions and 4 languages (`en`, `hi`, `hinglish`, `ta`), including **`11 / 11`** invalid-pincode rejections and `0` double-bookings. Actioned intents: **`183`** (`97` reattempts, `55` address updates, `31` prepaid switches). **Confirmed physical deliveries (`confirmed_rescued_shipments_count`) = `null` (`N/A`)** and **`cost_per_confirmed_rescued_shipment_inr` = `null` (`N/A`)**; the **INR 10** rescued-shipment target cannot be claimed offline because physical delivery confirmation and messaging/ops labor costs are absent.
- **Additional Synthetic Multilingual Simulation Matrix:** **`64 / 64 (100.0%)`** (`16/16` per language; `62` rules, `2` templates).
- **Live Neon PostgreSQL (Phase 2, `VERIFIED_LIVE`):** `PostgreSQL 18.7` direct SSL connection (`ssl_in_use=True`), `8/8` schema tables initialized, restart persistence, `SELECT ... FOR UPDATE`, duplicate `IntegrityError` protection, and `pg_try_advisory_lock` verified.
- **Live Gemini 3.5 Flash-Lite & Official TMS Sandbox (Phase 3, `VERIFIED_LIVE`):** Canonical `gemini-3.5-flash-lite` structured JSON fallback + live Gate 3 -> human approval -> Gate 2 zero-LLM reuse verified (`5` live calls); live sandbox tenant (`HTTP 201`) verified across reattempt, address update (`landmark` persisted), prepaid (`PREPAID_PENDING`), RTO (`RTO_CONFIRMED`), STOP opt-out, pincode check (`411021`/`999999`), lost-response `GET` reconciliation, and repeated `Idempotency-Key` server deduplication (`timeline_reattempt_entries=1`).

## Known Limitations & Unverified Items
- **Render Cloud Production Deployment (`APP_ENV=production`):** Blueprint (`render.yaml`, `scripts/render_build.sh`) verified locally (`tsc` + `vite build`), not yet deployed live to Render HTTPS.
- **Actioned Intents vs. Confirmed Physical Deliveries:** `reattempt`, `address_update`, and `prepaid` represent customer-confirmed TMS actions, not confirmed doorstep COD deliveries (`rescued_count`, `confirmed_deliveries_count`, `cost_per_confirmed_rescued_shipment_inr`, and `under_inr_10_threshold` return `null` / `N/A` when delivery evidence is unavailable).
- **Global-Admin Console:** `/api/ops/*` uses shared `OPS_USERNAME`/`OPS_PASSWORD` HTTP Basic auth (not per-tenant operator isolation); multi-tenant isolation applies to DB scoping and `/api/eval/*`.
- **Rules-First & Cue-Only AI Boundary:** Python rules (`rules_engine.py`) and human-approved cue patterns (`pattern_kb.py`) run before Gemini. Gate 3 sends strictly 6 allowlisted non-PII fields (`build_allowlisted_llm_representation`); expressions lacking safe allowlisted cues fall back to clarification rather than calling Gemini (`0` raw text/PII leakage). Gemini `confidence` (`>= 0.70`) is a heuristic threshold, not calibrated probability.
- **Background Worker & Concurrency Limits:** `BACKGROUND_WORKER_ENABLED=false` by default; Render free-tier sleep pauses background workers; SQLite supports 1 worker only; PgBouncer/Neon `-pooler.` URLs fail closed for `pg_try_advisory_lock`; `PerKeyRateLimiter` is process-local (not shared across separate OS processes); no Alembic migrations exist (`create_all()` initializes missing tables).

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

## AI Usage Log
| Phase | Date | AI Assistance Used | Scope & Verification |
| :--- | :--- | :--- | :--- |
| Phase 1 | 2026-12-21 | AI coding assistant | Created initial directory structure, Pydantic Settings config, `GET /api/health`, `scripts/profile_pilot.py`, tests, `docs/discovery.md`, `README.md`, and `ARCHITECTURE.md`. Verified via `pytest`, Uvicorn/TestClient check, `git check-ignore`, and synthetic non-PII profiling tests. |
| Phase 2 | 2026-12-21 | AI coding assistant | Implemented PII masking (`safety/pii.py`), SQLAlchemy 2 engine & ORM models (`database.py`, `models/`), Pydantic v2 TMS contracts & IST/pincode validators (`schemas/tms.py`), 30 req/min rate-limited & idempotent async TMS client (`tms/`), and NDR webhook/polling ingestion (`services/ndr_ingestion.py`, `api/webhooks.py`). Verified via `httpx.MockTransport` + in-memory SQLite tests. |
| Phase 3 | 2026-12-21 | AI coding assistant | Implemented multi-tenant `(tms_api_key_hash, awb)` isolation, multilingual `en`/`hi`/`hinglish`/`ta` engine (`language.py`, `templates.py`), safety guardrails (`guardrails.py`), 3-Gate Adaptive Intelligence (`rules_engine.py`, `pattern_kb.py`, PII-masked `llm_fallback.py`, `orchestrator.py`, `reminders.py`), `/api/eval/*` endpoints (`eval_routes.py`), and `evaluation/run_eval.py`. Verified via mocked pytest tests. |
| Phase 4 | 2026-12-21 | AI coding assistant | Ran offline 300-conversation eval and fixed Tamil virama (`\u0BCD`) boundary regex to reach `100.0%` mocked outcome accuracy (`300/300`, `60.85%` rule / `39.15%` template), added stdlib PBKDF2-HMAC encrypted `tms_api_key` storage (`safety/crypto.py`), built `/api/ops/*` + `/api/chat/*` + React/TypeScript/Tailwind Ops Console (`frontend/`), and wired single-origin FastAPI static serving. |
| Phase 5 | 2026-12-22 | AI coding assistant | Hardened Neon PostgreSQL / PgBouncer compatibility (`prepare_threshold=None`, `sslmode=require`), auth-gated UI & eval dashboard handling, honest actioned vs confirmed-delivery metrics, manual takeover reattempt/address UI controls, cue-based Gate 2 reuse, and Render deployment readiness tests. |
| Phase 2/3/4A | 2026-12-23 | AI coding assistant | Verified live Neon PostgreSQL 18.7 (`SELECT FOR UPDATE`, `pg_try_advisory_lock`, 8/8 tables), live `gemini-3.5-flash-lite` + 3-Gate learning lifecycle, live official TMS sandbox workflows (`REATTEMPT_SCHEDULED`, `address` + `landmark`, `PREPAID_PENDING`, `RTO_CONFIRMED`, `STOP`, lost-response dedup), Pilot Pack v1.1 (`300/300`, `11/11` pincode rejections), auto-outreach polling & clean release verification. |
