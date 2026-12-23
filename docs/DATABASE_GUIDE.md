# ResQFlow AI — Neon PostgreSQL Database Inspection Guide

This beginner-friendly guide explains what each PostgreSQL table stores, how tables link together, and how to inspect live application state safely in the **Neon SQL Editor** without relying only on the UI.

> **Privacy First:** Never select or export `customer_name`, `customer_phone`, `address_line1`, `encrypted_tms_key`, or API secrets when running diagnostics. Use the pre-sanitized queries in [`docs/database_inspection.sql`](./database_inspection.sql).

---

## 1. What Each of the 8 Tables Stores

| Table | Purpose | Key Linking Columns |
|---|---|---|
| `shipments` | One row per tenant-scoped failed COD shipment (NDR). Tracks `status`, `reason_code`, `opted_out`, `preferred_language`, `city`, `pincode`. | `id`, `(tms_api_key_hash, awb)` |
| `conversations` | One WhatsApp recovery thread per failed shipment. Tracks `state`, `assigned_mode` (`ai` / `human`), `pending_action`, `pending_payload_json`, `resolved_outcome`. | `id` (UUID), `shipment_id` -> `shipments.id` |
| `messages` | Chronological customer, AI agent, and human operator turns (`sender`, `text`, `intent_detected`, `resolution_source`). | `conversation_id` -> `conversations.id` |
| `shipment_timeline_events` | Immutable audit log (`ndr_ingested`, `outreach_sent`, `reattempt_confirmed`, `reattempt_executed`, `duplicate_confirmation_ignored`, `insufficient_safe_cues_for_llm`). | `shipment_id` -> `shipments.id` |
| `tms_idempotency_records` | Tracks every external TMS write attempt using `logical_action_key` + `idempotency_key`, HTTP status (`http_status`), retries (`attempt_count`), and `status` (`pending`, `succeeded`, `reconciled`, `failed_permanent`). | `logical_action_key`, `awb` |
| `pattern_candidates` | PII-free generalized cue signatures extracted from unknown turns (`status = 'pending_approval'`), waiting for Ops approval. | `id` |
| `approved_patterns` | Human-approved Gate 2 rules (`is_active = TRUE`) matched deterministically before calling Gemini. | `id` |
| `brand_configs` | Per-brand tone, language allowlist (`languages_json`), and allowed recovery actions (`allowed_actions_json`). | `brand` |

---

## 2. Which Tables Change at Each Step of a Conversation

1. **New Shipment Ingested (`POST /api/ops/sandbox/bootstrap`, polling, or `POST /api/eval/conversations`):**
   - Inserts into `shipments` (`status = 'open'`)
   - Inserts `ndr_ingested` into `shipment_timeline_events`
   - Starts initial outreach in `conversations` (`state = 'awaiting_reply'`), saves greeting in `messages`, logs `outreach_sent` in `shipment_timeline_events`.
2. **Customer Sends a Request (e.g. `"कल शाम को डिलीवरी कर देना।"`):**
   - Appends customer message to `messages`.
   - Updates `conversations`: `state = 'awaiting_confirmation'`, `pending_action = 'reattempt'`, `pending_payload_json = {"date": "2026-12-24", "slot": "evening"}`.
   - Appends agent confirmation question to `messages` (`intent_detected = 'reattempt'`, `resolution_source = 'rule'`).
   - **Important:** `tms_idempotency_records` still has **0 rows** — no TMS write happens before confirmation!
3. **Customer Confirms (e.g. `"हाँ, पक्का कर दो।"`):**
   - Appends customer reply to `messages`.
   - Acquires PostgreSQL row lock (`FOR UPDATE`), revalidates date/slot, creates a `tms_idempotency_records` row (`status = 'pending'`), sends `POST /v1/shipments/{awb}/reattempt` with `Idempotency-Key`, and updates `tms_idempotency_records` to `status = 'succeeded'` (`http_status = 200`).
   - Updates `shipments.status = 'reattempt_scheduled'`.
   - Updates `conversations`: `state = 'resolved'`, `resolved_outcome = 'reattempt'`, `pending_action = NULL`, `pending_payload_json = NULL`, `resolved_at = NOW()`.
   - Logs `reattempt_executed` + `reattempt_confirmed` in `shipment_timeline_events` and reply in `messages`.

---

## 3. How to Diagnose Common Operational Questions

- **How to identify a newly created shipment:** Run **Query 02** (lists `shipments` ordered by `created_at DESC` in both UTC and `Asia/Kolkata` IST).
- **How to check pending confirmations (and spot stuck threads):** Run **Query 05** or **Query 23**.
- **How to identify a failed or pending TMS write-back:** Run **Query 11** (`tms_idempotency_records` where `status NOT IN ('succeeded', 'reconciled')`).
- **How to distinguish app persistence from actual TMS success:**
  - `conversations.state = 'resolved'` only tells you what ResQFlow AI recorded internally.
  - External TMS execution is only evidenced by a `tms_idempotency_records` row with `status IN ('succeeded', 'reconciled')` (or by calling `GET /v1/shipments/{awb}` on the TMS API). Physical delivery confirmation 1–3 days later is **not** stored by default in local offline runs.
- **How to identify newly learned patterns:** Run **Query 12** for pending human review candidates (`pattern_candidates`) and **Query 13** for active approved Gate 2 rules (`approved_patterns`).

---

## 4. Running These Queries in Neon SQL Editor

1. Open your Neon Console -> select your project -> click **SQL Editor**.
2. Open [`docs/database_inspection.sql`](./database_inspection.sql), copy any numbered query (`01`–`23`), and replace any filter placeholders (`'00000000-...'`, `WHERE s.id = 0`) before executing. Also note that `tms_idempotency_records` scopes writes via `logical_action_key` prefix (`SPLIT_PART(logical_action_key, ':', 1) = tms_api_key_hash`) because that table has no `shipment_id` foreign key.
3. All timestamps in PostgreSQL columns are `TIMESTAMP` stored in **UTC**; the queries convert them for readability using `AT TIME ZONE 'Asia/Kolkata'`.
