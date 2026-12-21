# ResQFlow AI

AI-powered failed-delivery Cash-on-Delivery (COD) recovery platform for the India AI Open Round 2 Forward Deployed Engineer challenge.

> **Current Stage:** Phase 1 Foundation Complete (Minimal Backend Skeleton, Configuration, Profiling Script, Architecture & Discovery Docs). Database, TMS integration, LLM orchestration, evaluation endpoints, and frontend UI are **planned** for subsequent phases.

## Project Overview
Approximately 18% of COD shipments fail on the first attempt across 2,000 D2C brands, driving a 31% pilot Return-to-Origin (RTO) baseline and INR 150–200 loss per returned shipment. ResQFlow AI aims to reach customers within 30 minutes via multilingual WhatsApp-style chat (English, Hindi, Hinglish, and Tamil), apply deterministic safety and consent rules before performing confirmed TMS updates, and hand off edge cases to a 40-person operations console.

## Tech Stack
- **Backend (Phase 1+):** Python 3.11+ compatible, FastAPI, Pydantic v2, Pydantic Settings, SQLAlchemy 2, HTTPX, Pytest, Uvicorn
- **Database (Planned):** Supabase PostgreSQL (production)
- **Frontend (Planned):** React, TypeScript, Vite, Tailwind CSS
- **Deployment Target (Planned):** Render (single-origin deployment serving compiled React frontend through FastAPI)

## Windows Local Setup (PowerShell)
1. Clone the repository and open PowerShell in the project root (`resqflow-ai`):
   ```powershell
   git clone https://github.com/priyam242/resqflow-ai.git
   cd resqflow-ai
   ```
2. Create and activate a local virtual environment (using `uv` or `python -m venv`):
   ```powershell
   uv venv .venv
   .\.venv\Scripts\Activate.ps1
   uv pip install -r backend\requirements.txt
   ```
   *(Alternative with standard `python` / `pip`:)*
   ```powershell
   python -m venv .venv
   .\.venv\Scripts\Activate.ps1
   pip install -r backend\requirements.txt
   ```

## Environment Configuration
Copy `.env.example` to `.env` for local overrides when later phases are enabled (Phase 1 `/api/health` starts with **no** `.env` file and **no** external credentials):
```powershell
Copy-Item .env.example .env
```
Key rules:
- `EVAL_ENABLED` defaults to `false`.
- Never commit `.env`, `.jsonl` customer datasets, or `.zip` archives.
- Never log secrets or customer PII.

## How to Run Backend
Run Uvicorn from the repository root using the workspace `.venv`:
```powershell
.\.venv\Scripts\python.exe -m uvicorn app.main:app --app-dir backend --reload
```
Then verify:
```powershell
Invoke-RestMethod -Uri http://127.0.0.1:8000/api/health
```
Expected response:
```json
{"status": "ok", "service": "resqflow-ai"}
```

## How to Run Tests
Run the pytest suite without any `.env` file or external API keys:
```powershell
.\.venv\Scripts\python.exe -m pytest -v
```

## Local Pilot Dataset Profiling
Run the non-PII streaming profiler against a local pilot pack directory containing `ndr_events.jsonl` and `sample_conversations.jsonl`:
```powershell
.\.venv\Scripts\python.exe scripts\profile_pilot.py <path-to-pilot-pack-dir> --output docs\dataset_profile.json
```
This prints aggregate non-PII metrics to the terminal and writes `docs/dataset_profile.json` without exposing raw messages, names, addresses, phone numbers, or shipment IDs.

## Feature Status Checklist
- [x] **Implemented (Phase 1):** Modular repository layout (`backend/`, `frontend/`, `docs/`, `scripts/`, `evaluation/`)
- [x] **Implemented (Phase 1):** Pydantic Settings configuration with zero-credential boot
- [x] **Implemented (Phase 1):** `GET /api/health` liveness endpoint & pytest test
- [x] **Implemented (Phase 1):** Streaming non-PII pilot profiling script (`scripts/profile_pilot.py`) & synthetic test
- [x] **Implemented (Phase 1):** Discovery document (`docs/discovery.md`) and Architecture specification (`ARCHITECTURE.md`)
- [ ] **Planned:** PostgreSQL / SQLAlchemy models and Alembic migrations
- [ ] **Planned:** Deterministic safety, consent, `STOP` opt-out, and PII-masking engine (`backend/app/safety/`)
- [ ] **Planned:** Conversation state machine and Pydantic-validated LLM fallback (`backend/app/intelligence/`)
- [ ] **Planned:** TMS sandbox client with rate limiting, `Retry-After`, idempotency keys, and polling reconciliation (`backend/app/tms/`)
- [ ] **Planned:** Flag-gated evaluation endpoints (`POST /api/eval/conversations`, `POST /api/eval/conversations/{id}/messages`)
- [ ] **Planned:** React + TypeScript + Vite + Tailwind operations console (`frontend/`)

## Future Deployment (Planned)
- **Single-Origin Render Web Service:** Build the Vite React bundle (`frontend/dist`) and serve static assets directly from FastAPI while routing `/api/*` to backend handlers.
- **Persistent Storage:** Connect `DATABASE_URL` to Supabase PostgreSQL.

## AI Usage Log
| Phase | Date | AI Assistance Used | Scope & Verification |
| :--- | :--- | :--- | :--- |
| Phase 1 | 2026-12-21 | AI coding assistant | Created initial directory structure, Pydantic Settings config, `GET /api/health`, `scripts/profile_pilot.py`, tests, `docs/discovery.md`, `README.md`, and `ARCHITECTURE.md`. Verified locally via `pytest`, Uvicorn/TestClient check, `git check-ignore`, and synthetic non-PII profiling tests. No live customer data, external APIs, or fabricated accuracy metrics were used. |
