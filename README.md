# ResQFlow AI

**Recover failed cash-on-delivery shipments in English, हिन्दी, Hinglish and தமிழ்.**

[Open the live demo](https://resqflow-ai-hk99.onrender.com/) · [Discovery](docs/discovery.md) · [Architecture](ARCHITECTURE.md) · [Walkthrough](docs/walkthrough_prep.md) · [CI results](https://github.com/priyam242/resqflow-ai/actions/workflows/quality_checks.yml)

About 18% of COD orders in the Delhivery brief fail on the first attempt. Each parcel returned to the seller costs the brand ₹150–₹200. ResQFlow reads non-delivery reports (NDRs), asks customers how to proceed and records confirmed actions in the transport management system (TMS). Operators can inspect the timeline and take over uncertain cases.

## Try a recovery in 90 seconds

1. Choose **Explore Demo** on the [sign-in page](https://resqflow-ai-hk99.onrender.com/). No credentials are required. Open **Live Operations** and select **DEMOAWB00006**.
2. Choose **English**, then reschedule delivery. Pick an available date and slot. Review the proposal and inspect the TMS ledger before confirming.
3. Choose **Go back** to change the proposal, or confirm it and inspect the timeline. The completed conversation becomes read-only.
4. Use **Reset Demo** to restore the six examples. Try a different language or correct an address with a landmark and six-digit PIN.

![A Hindi cancellation request awaiting customer consent. The ledger on the right is still empty.](docs/demo.webp)

The public demo uses synthetic shipments and simulated writes. The authenticated console uses live sandbox data. The evaluator accepts free text independently of the dropdowns. No real customers receive messages from the demo.

## How a decision reaches the TMS

| Stage | What happens | Implementation |
| --- | --- | --- |
| Intake | Poll paginated NDRs and associate shipments with their sandbox tenant. | [Ingestion](backend/app/services/ndr_ingestion.py) |
| Conversation | Handle STOP and human ownership. Validate guided choices or interpret multilingual text through rules, approved patterns and a restricted Gemini fallback. | [Orchestrator](backend/app/intelligence/orchestrator.py) |
| Consent | Check the proposal, date, slot or address. Require explicit approval before a delivery change. STOP takes effect immediately. | [Decisions](backend/app/intelligence/confirmation.py) |
| Write-back | Reuse the action key and check remote state after an uncertain response. Escalate unresolved outcomes for review. | [TMS client](backend/app/tms/client.py) |
| Follow-up | Send one reminder after inactivity, then escalate if there is still no reply. | [Reminders](backend/app/services/reminders.py) |

## Judge API

Use a fresh shipment from the [official sandbox](https://d2fx6o52qv8n2b.cloudfront.net/) and its own tenant key. The live base URL is `https://resqflow-ai-hk99.onrender.com`. No operator login is needed for these routes when `EVAL_ENABLED=true`.

| POST path | JSON body | Returns |
| --- | --- | --- |
| `/api/eval/conversations` | `{"awb":"<sandbox AWB>","tms_api_key":"<tenant key>"}` | `conversation_id` and opening `messages` |
| `/api/eval/conversations/{id}/messages` | `{"text":"Tomorrow evening please"}` | `messages` containing the agent replies |

Read each reply before confirming. A proposed slot can change if the requested date is a Sunday. [See the full contract](backend/app/api/eval_routes.py) and [how to verify the result](docs/walkthrough_prep.md).

## Evidence and limits

| Check | Observed on 27 December 2026 |
| --- | --- |
| [Main CI at a104122](https://github.com/priyam242/resqflow-ai/actions/runs/52065908765) | 588 backend tests passed, 3 skipped in that job. The frontend build and separate PostgreSQL job passed. All three skipped cases passed locally with built assets and disposable PostgreSQL. |
| [Pilot replay](evaluation/run_eval.py) | 300 of 300 provided conversations matched expected outcomes with simulated TMS responses. Hidden test performance is unknown. |
| [Live sandbox checks](docs/walkthrough_prep.md) | Four starts and seven customer turns returned HTTP 200. Shipment reads confirmed a reattempt, a payment link request and STOP. An unconfirmed suggestion left the shipment unchanged. |
| Operations | Filters, human takeover, per-shipment timelines and action metrics are available. A scheduled attempt or payment link does not establish physical delivery, payment or realized savings. |

Voice calls are simulated. Physical rescue rate and cost per confirmed rescue require delivery feedback. GitHub scheduling is best effort. The internal worker can run only while the web process is awake. [Check maintenance runs](https://github.com/priyam242/resqflow-ai/actions/workflows/maintenance_cron.yml) separately from CI.

## Run locally

Use Python 3.12 and Node.js 20.18 or later with npm. From the repository root, create a virtual environment and activate it with `source .venv/bin/activate` on macOS/Linux or `.\.venv\Scripts\Activate.ps1` in PowerShell.

```sh
python -m venv .venv
# Activate the environment before continuing.
python -m pip install -r backend/requirements.txt
python scripts/init_local_env.py
npm ci --prefix frontend
npm run build --prefix frontend
python -m uvicorn app.main:app --app-dir backend --reload
```

Open [localhost:8000](http://127.0.0.1:8000/). Use the credentials you chose during initialization for local operator access. Never commit your local configuration or sandbox data. See [.env.example](.env.example) for the available settings.

### Reproduce the tests

```sh
python -m pytest backend/tests -q -rs
python evaluation/run_eval.py --pilot-dir "<unpacked pilot directory>" --output local-eval.json
```

Build the frontend before running the bundle test. For the migration and concurrency tests, use an isolated PostgreSQL server on port 55432 or set `RESQFLOW_TEST_PG_ADMIN_URL` to a **disposable** test server. Keep the pilot data outside the repository.

### Deployment

[Render configuration](render.yaml) · [Database guide](docs/DATABASE_GUIDE.md) · [Health](https://resqflow-ai-hk99.onrender.com/api/health) · [Readiness](https://resqflow-ai-hk99.onrender.com/api/ready)

FastAPI serves the React and TypeScript build from one origin. Production uses Neon PostgreSQL, SQLAlchemy and Alembic. Configure database, app, operator and integration secrets through the hosting environment. Keep a single application worker while rate limits are process-local. See [deployment trade-offs](ARCHITECTURE.md#11-deployment-trade-offs--scaling-limitations).

## AI usage log

AI coding assistants helped with implementation, test scenarios, debugging and documentation. Runtime Gemini receives allowlisted cues and has no direct TMS write access. [Development history and verification](docs/AI_USAGE.md).
