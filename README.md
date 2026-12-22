# ResQFlow AI

AI-powered failed-delivery Cash-on-Delivery (COD) recovery platform for the **India AI Open Round 2 (Forward Deployed Engineer)** challenge.

> **Current Stage:** **Incomplete Local Checkpoint** — NOT a production-ready release. Automated tests (`backend/tests/`) currently use **mocked TMS/Gemini transports and SQLite**. Real **TMS sandbox, Google Gemini, Supabase PostgreSQL, and Render** integrations have **not** been verified live, and production Gemini/database credentials are not configured here.

## Project Overview
Approximately 18% of COD shipments fail on the first attempt across 2,000 D2C brands, driving a 31% pilot Return-to-Origin (RTO) baseline and INR 150–200 loss per returned shipment. ResQFlow AI initiates outreach within 30 minutes via multilingual WhatsApp-style chat (English, Devanagari Hindi, Hinglish, and Tamil), enforces deterministic safety and `Asia/Kolkata` delivery rules via a 3-Gate Adaptive Intelligence pipeline, executes idempotent TMS updates with lost-response reconciliation, and provides a light-mode Operations Console with Human Takeover and localized Voice IVR fallback.

## Tech Stack
- **Backend:** Python 3.11+ (tested on 3.12/3.14), FastAPI, Pydantic v2, Pydantic Settings, SQLAlchemy 2, psycopg v3, HTTPX, Pytest, Uvicorn
- **Database:** SQLite (zero-config local dev) / Supabase PostgreSQL (Transaction Pooler port 6543 with `prepare_threshold=None`)
- **Frontend:** React 19, TypeScript, Vite 6, Tailwind CSS v3.4.17 (`frontend/dist` served single-origin from FastAPI when built)
- **Deployment Blueprint:** Render Web Service (`render.yaml` + `scripts/render_build.sh`) + Supabase PostgreSQL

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
Copy `.env.example` to `.env` only when overriding defaults locally (the app, `/api/health`, and the full pytest suite run cleanly with **no** `.env` file and **no** external credentials):
```powershell
Copy-Item .env.example .env
```
Key rules:
- `TMS_BASE_URL` defaults to `https://d2fx6o52qv8n2b.cloudfront.net` in `.env.example` and `render.yaml`.
- `EVAL_ENABLED` defaults to `false` locally (set `true` on Render for automated judge evaluation). Evaluator endpoints (`/api/eval/*`) remain distinct from Operations auth.
- `OPS_USERNAME` and `OPS_PASSWORD` enforce server-side HTTP Basic authentication on all `/api/ops/*` and `/api/chat/*` endpoints (failing closed with HTTP `503`/`401` when unset or invalid). **Design note:** This is a **global-admin** Operations Console, **not** per-tenant operator isolation.
- `TMS_WEBHOOK_ENABLED` defaults to `false` because the TMS sandbox webhook registration contract does not support HMAC signatures (optional `TMS_WEBHOOK_SECRET` guards `/api/webhooks/tms` when enabled; in `production`, missing `TMS_WEBHOOK_SECRET` or `TMS_API_KEY` fails closed with `503`).
- `BACKGROUND_WORKER_ENABLED` defaults to `false`. When `true` in a single-worker deployment (or via `POST /api/ops/maintenance/run`), `scheduler.py` runs NDR polling (for configured `TMS_API_KEY`), 1-reminder escalation, and per-tenant pending `STOP` sync retries (resolving each shipment's matching encrypted tenant key or skipping safely if unavailable). **Important operational limits:** when `BACKGROUND_WORKER_ENABLED=false` or when a free-tier Render instance is sleeping, 30-minute outreach and 60-minute reminders are **not** guaranteed. On Supabase transaction pooling (port `6543`), session-level `pg_try_advisory_lock` is unsafe across pooled transactions, so `run_maintenance_cycle` fails closed (`skipped_unsafe_transaction_pooler_lock`); multi-worker SQLite is also unsupported (`--workers 1` only).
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
- **300-Conversation Evaluation Harness:**
  ```powershell
  .\.venv\Scripts\python.exe evaluation\run_eval.py --pilot-dir "<PATH_TO_PILOT_PACK>" --output docs\eval_report.json
  ```

## Simulated 300-Conversation Evaluation Summary (Non-PII, Mocked TMS)
Computed locally via `evaluation/run_eval.py` against an in-memory simulated TMS (`MockTransport`), **not** a live TMS or live Gemini run. The generated report files (`docs/eval_report.json` and `docs/dataset_profile.json`) are **optional and excluded from this checkpoint** pending publication review; `GET /api/ops/eval-summary` returns `null` entries when absent. Simulated results are **not** live delivery accuracy:
- **Overall Outcome & Field Accuracy (Simulated):** `100.0%` (`300 / 300` passed across the 9 gold actions and 4 languages: `en`, `hi`, `hinglish`, `ta`)
- **Gate Resolution Split:** `60.85%` Gate 1 Python Rules · `39.15%` Templates · `0%` External LLM calls exercised
- **Cost per Rescued Shipment (Simulated):** `₹0.00` (scheduled/actioned intents only — **a scheduled reattempt is not confirmed delivery**)
- **Double-Booking Count (Simulated):** `0`

## Known Limitations & Unverified Items
- Live **TMS sandbox**, **Gemini API**, **Supabase PostgreSQL**, and **Render** deployments remain **unverified**.
- Scheduled actions (`reattempt`, `address_update`, `prepaid`) indicate **customer-confirmed intents**, not confirmed physical deliveries (`confirmed_deliveries_count` returns `null` / `N/A`).
- The Operations Console is **global-admin** (`/api/ops/*` and `/api/chat/*` share `OPS_USERNAME`/`OPS_PASSWORD` HTTP Basic auth), **not** per-tenant operator isolation.
- External AI privacy uses a strict allowlisted cue representation (`build_allowlisted_llm_representation`); unfamiliar idioms without matching cues clarify safely instead of guessing.
- Background scheduling is off by default (`BACKGROUND_WORKER_ENABLED=false`), Render free-tier instances sleep when idle, SQLite supports 1 worker only, and Supabase port `6543` transaction pooling fails closed on session advisory locks (`skipped_unsafe_transaction_pooler_lock`).
- Multi-worker PostgreSQL `SELECT ... FOR UPDATE` and `pg_try_advisory_lock` concurrency remain unverified against a live PostgreSQL instance.

## Render + Supabase PostgreSQL Deployment
1. Create a Supabase project and copy the **Transaction Pooler (port `6543`)** PostgreSQL connection string.
2. Push this repository to GitHub and connect it to Render as a Blueprint (`render.yaml`).
3. Set the secret environment variables in the Render dashboard (`sync: false` keys):
   - `DATABASE_URL` = Supabase Transaction Pooler URI (`postgresql://...`)
   - `APP_SECRET_KEY` = strong random secret (used to encrypt tenant `tms_api_key` values in DB)
   - `GEMINI_API_KEY` = optional Gemini API key for Gate 3 fallback on novel expressions
4. Render runs `bash scripts/render_build.sh` (pip install + Vite production build) and starts `uvicorn app.main:app --app-dir backend --host 0.0.0.0 --port $PORT` with health check `/api/health`.

## Feature Status Checklist
- [x] **Implemented (Phase 1):** Modular structure, Pydantic Settings zero-credential boot, `GET /api/health`, `scripts/profile_pilot.py`, `docs/discovery.md`, `ARCHITECTURE.md`
- [x] **Implemented (Phase 2):** PII masking & log scrubbing (`safety/pii.py`), SQLAlchemy 2 models (`database.py`, `models/`), IST & pincode validators (`schemas/tms.py`), 30 req/min rate-limited & idempotent `TmsClient`, webhook & polling reconciliation
- [x] **Implemented (Phase 3):** Multi-tenant `(tms_api_key_hash, awb)` isolation, multilingual `en`/`hi`/`hinglish`/`ta` engine, deterministic guardrails, 3-Gate Adaptive Intelligence (`rules_engine.py`, `pattern_kb.py`, PII-masked `llm_fallback.py`, `orchestrator.py`, `reminders.py`), `/api/eval/*` endpoints, `evaluation/run_eval.py`
- [x] **Implemented (Phase 4):** `300/300` verified eval accuracy, PBKDF2-HMAC encrypted restart-safe eval keys (`safety/crypto.py`), `/api/ops/*` + `/api/chat/*` + live sandbox bootstrapper + Voice IVR fallback, Light-Mode React Operations Console (`frontend/`), single-origin FastAPI serving
- [x] **Implemented (Phase 5):** Supabase port 6543 transaction pooler hardening (`prepare_threshold=None`, `sslmode=require`), `render.yaml` + strict-LF `scripts/render_build.sh`, deployment readiness regression tests, and `docs/walkthrough_prep.md`

## AI Usage Log
| Phase | Date | AI Assistance Used | Scope & Verification |
| :--- | :--- | :--- | :--- |
| Phase 1 | 2026-12-21 | AI coding assistant | Created initial directory structure, Pydantic Settings config, `GET /api/health`, `scripts/profile_pilot.py`, tests, `docs/discovery.md`, `README.md`, and `ARCHITECTURE.md`. Verified via `pytest`, Uvicorn/TestClient check, `git check-ignore`, and synthetic non-PII profiling tests. |
| Phase 2 | 2026-12-21 | AI coding assistant | Implemented PII masking (`safety/pii.py`), SQLAlchemy 2 engine & ORM models (`database.py`, `models/`), Pydantic v2 TMS contracts & IST/pincode validators (`schemas/tms.py`), 30 req/min rate-limited & idempotent async TMS client (`tms/`), and NDR webhook/polling ingestion (`services/ndr_ingestion.py`, `api/webhooks.py`). Verified via `httpx.MockTransport` + in-memory SQLite tests and a non-PII sandbox smoke check. |
| Phase 3 | 2026-12-21 | AI coding assistant | Implemented multi-tenant `(tms_api_key_hash, awb)` isolation, multilingual `en`/`hi`/`hinglish`/`ta` engine (`language.py`, `templates.py`), safety guardrails (`guardrails.py`), 3-Gate Adaptive Intelligence (`rules_engine.py`, `pattern_kb.py`, PII-masked `llm_fallback.py`, `orchestrator.py`, `reminders.py`), `/api/eval/*` endpoints (`eval_routes.py`), and `evaluation/run_eval.py`. Verified via 24 pytest tests, live TMS sandbox `/api/eval/*` end-to-end smoke check, and 10-case synthetic eval run. |
| Phase 4 | 2026-12-21 | AI coding assistant | Ran 300-conversation eval and fixed Tamil virama (`\u0BCD`) boundary regex to reach `100.0%` accuracy (`300/300`), added stdlib PBKDF2-HMAC encrypted `tms_api_key` storage (`safety/crypto.py`), built `/api/ops/*` + `/api/chat/*` + sandbox bootstrapper + Voice IVR fallback, built React/TypeScript/Tailwind Ops Console (`frontend/`), and wired single-origin FastAPI static serving. Verified via `npm run build`, 26 pytest tests, and live sandbox E2E check. |
| Phase 5 | 2026-12-21 | AI coding assistant | Hardened Supabase port 6543 PgBouncer compatibility (`prepare_threshold=None`, `sslmode=require`), created `render.yaml` and LF-enforced `scripts/render_build.sh`, added `test_deployment_readiness.py` regression suite, created `docs/walkthrough_prep.md`, and finalized `README.md` and `ARCHITECTURE.md`. Verified via full pytest suite, LF byte check, live local Uvicorn server check, and git cleanliness audit. |
