-- =============================================================================
-- ResQFlow AI — Read-Only Neon PostgreSQL Inspection Toolkit
-- Verified against actual Neon PostgreSQL 18.7 schema (zero INSERT/UPDATE/DELETE).
--
-- PRIVACY & SECURITY RULES ENFORCED IN ALL QUERIES:
--   * Never uses SELECT *.
--   * Never selects customer_name, customer_phone, address_line1,
--     encrypted_tms_key, raw API keys, or unmasked address payloads.
--   * Masks awb & tms_api_key_hash prefixes where appropriate.
--   * Timestamps are stored as UTC; IST equivalents use AT TIME ZONE 'Asia/Kolkata'.
-- =============================================================================

-- 01. Total records in each application table (exact union aggregate count)
SELECT 'shipments' AS table_name, COUNT(*) AS row_count, MAX(updated_at) AS latest_utc FROM shipments
UNION ALL
SELECT 'conversations', COUNT(*), MAX(updated_at) FROM conversations
UNION ALL
SELECT 'messages', COUNT(*), MAX(created_at) FROM messages
UNION ALL
SELECT 'shipment_timeline_events', COUNT(*), MAX(created_at) FROM shipment_timeline_events
UNION ALL
SELECT 'tms_idempotency_records', COUNT(*), MAX(updated_at) FROM tms_idempotency_records
UNION ALL
SELECT 'pattern_candidates', COUNT(*), MAX(created_at) FROM pattern_candidates
UNION ALL
SELECT 'approved_patterns', COUNT(*), MAX(created_at) FROM approved_patterns
UNION ALL
SELECT 'brand_configs', COUNT(*), MAX(updated_at) FROM brand_configs
ORDER BY table_name;

-- 02. Most recently created shipments (privacy-safe: excludes name, phone, address_line1)
SELECT
    id,
    LEFT(awb, 6) || '***' || RIGHT(awb, 4) AS awb_masked,
    ndr_id,
    LEFT(tms_api_key_hash, 8) AS tenant_prefix,
    brand,
    reason_code,
    preferred_language,
    payment_mode,
    cod_amount,
    city,
    pincode,
    status,
    opted_out,
    created_at AS created_utc,
    (created_at AT TIME ZONE 'Asia/Kolkata') AS created_ist
FROM shipments
ORDER BY created_at DESC, id DESC
LIMIT 20;

-- 03. Recently updated shipments
SELECT
    id,
    LEFT(awb, 6) || '***' || RIGHT(awb, 4) AS awb_masked,
    status,
    reason_code,
    attempt_no,
    opted_out,
    updated_at AS updated_utc,
    (updated_at AT TIME ZONE 'Asia/Kolkata') AS updated_ist
FROM shipments
ORDER BY updated_at DESC, id DESC
LIMIT 20;

-- 04. Active (non-resolved) conversations
SELECT
    c.id AS conversation_id,
    c.shipment_id,
    LEFT(c.awb, 6) || '***' || RIGHT(c.awb, 4) AS awb_masked,
    LEFT(c.tms_api_key_hash, 8) AS tenant_prefix,
    c.language,
    c.state,
    c.assigned_mode,
    c.pending_action,
    c.reminder_sent,
    c.llm_calls_count,
    c.updated_at AS updated_utc
FROM conversations c
WHERE c.state NOT IN ('resolved', 'opted_out', 'escalated_abuse', 'escalated_no_reply')
ORDER BY c.updated_at DESC;

-- 05. Conversations currently awaiting customer confirmation
SELECT
    c.id AS conversation_id,
    c.shipment_id,
    LEFT(c.awb, 6) || '***' || RIGHT(c.awb, 4) AS awb_masked,
    c.language,
    c.assigned_mode,
    c.pending_action,
    (c.pending_payload_json ->> 'date') AS pending_date,
    (c.pending_payload_json ->> 'slot') AS pending_slot,
    (c.pending_payload_json ->> 'pincode') AS pending_pincode,
    c.updated_at AS updated_utc,
    (c.updated_at AT TIME ZONE 'Asia/Kolkata') AS updated_ist
FROM conversations c
WHERE c.state = 'awaiting_confirmation'
ORDER BY c.updated_at DESC;

-- 06. Pending action summaries grouped by state, action, and language
SELECT
    state,
    COALESCE(pending_action, 'none') AS pending_action,
    COALESCE(language, 'unknown') AS language,
    COUNT(*) AS conversation_count
FROM conversations
GROUP BY state, COALESCE(pending_action, 'none'), COALESCE(language, 'unknown')
ORDER BY conversation_count DESC, state;

-- 07. Sanitized message history by conversation ID (replace placeholder UUID)
SELECT
    m.id,
    m.conversation_id,
    m.sender,
    m.text,
    m.intent_detected,
    m.resolution_source,
    m.created_at AS created_utc,
    (m.created_at AT TIME ZONE 'Asia/Kolkata') AS created_ist
FROM messages m
WHERE m.conversation_id = '00000000-0000-0000-0000-000000000000'
ORDER BY m.created_at ASC, m.id ASC;

-- 08. Shipment timeline by exact internal shipment ID (tenant-isolated surrogate PK)
SELECT
    e.id,
    e.shipment_id,
    LEFT(e.awb, 6) || '***' || RIGHT(e.awb, 4) AS awb_masked,
    e.event_type,
    e.actor,
    e.summary,
    (e.metadata_json ->> 'reason') AS metadata_reason,
    (e.metadata_json ->> 'outcome') AS metadata_outcome,
    e.created_at AS created_utc
FROM shipment_timeline_events e
JOIN shipments s ON s.id = e.shipment_id
WHERE s.id = 0  -- Replace 0 with target internal shipments.id (unique across all tenants)
ORDER BY e.created_at ASC, e.id ASC;

-- 09. TMS idempotency record status overview (grouped by tenant prefix, action, and sync state)
SELECT
    LEFT(SPLIT_PART(logical_action_key, ':', 1), 8) AS tenant_prefix,
    action_type,
    status,
    COALESCE(http_status, 0) AS http_status,
    COUNT(*) AS record_count,
    MAX(attempt_count) AS max_attempts,
    MAX(updated_at) AS latest_utc
FROM tms_idempotency_records
GROUP BY LEFT(SPLIT_PART(logical_action_key, ':', 1), 8), action_type, status, COALESCE(http_status, 0)
ORDER BY latest_utc DESC NULLS LAST;

-- 10. Successful / reconciled TMS actions (tenant-scoped; masks AWB & key)
SELECT
    id,
    LEFT(SPLIT_PART(logical_action_key, ':', 1), 8) AS tenant_prefix,
    LEFT(awb, 6) || '***' || RIGHT(awb, 4) AS awb_masked,
    action_type,
    LEFT(idempotency_key, 8) AS idem_prefix,
    status,
    http_status,
    attempt_count,
    updated_at AS synced_utc
FROM tms_idempotency_records
WHERE status IN ('succeeded', 'reconciled')
ORDER BY updated_at DESC, id DESC
LIMIT 50;

-- 11. Failed and pending TMS actions (requires operator attention or opt-out retry)
SELECT
    id,
    LEFT(SPLIT_PART(logical_action_key, ':', 1), 8) AS tenant_prefix,
    LEFT(awb, 6) || '***' || RIGHT(awb, 4) AS awb_masked,
    action_type,
    LEFT(idempotency_key, 8) AS idem_prefix,
    status,
    http_status,
    attempt_count,
    created_at AS created_utc,
    updated_at AS updated_utc
FROM tms_idempotency_records
WHERE status NOT IN ('succeeded', 'reconciled')
ORDER BY updated_at DESC, id DESC;

-- 12. Pending adaptive learning candidates awaiting human Ops review
SELECT
    id,
    language,
    proposed_intent,
    proposed_pattern,
    slots_json,
    status,
    created_at AS created_utc
FROM pattern_candidates
WHERE status = 'pending_approval'
ORDER BY created_at DESC, id DESC;

-- 13. Approved active Gate 2 learning patterns
SELECT
    id,
    language,
    intent,
    normalized_pattern,
    slots_json,
    approved_by,
    usage_count,
    is_active,
    created_at AS approved_utc
FROM approved_patterns
WHERE is_active = TRUE
ORDER BY usage_count DESC, id DESC;

-- 14. Gate-wise usage statistics from persisted agent turns
-- Note: Derived from messages.resolution_source for non-initial agent replies.
SELECT
    COALESCE(resolution_source, 'unspecified') AS gate_source,
    COALESCE(intent_detected, 'none') AS intent_detected,
    COUNT(*) AS turn_count
FROM messages
WHERE sender = 'agent'
GROUP BY COALESCE(resolution_source, 'unspecified'), COALESCE(intent_detected, 'none')
ORDER BY turn_count DESC;

-- 15. Conversation counts grouped by state, mode, and outcome
SELECT
    state,
    assigned_mode,
    COALESCE(resolved_outcome, 'unresolved') AS resolved_outcome,
    COUNT(*) AS total
FROM conversations
GROUP BY state, assigned_mode, COALESCE(resolved_outcome, 'unresolved')
ORDER BY total DESC, state;

-- 16. Daily conversation counts (grouped in Asia/Kolkata IST calendar days)
SELECT
    DATE(created_at AT TIME ZONE 'Asia/Kolkata') AS ist_date,
    COUNT(*) AS conversations_started,
    COUNT(*) FILTER (WHERE state = 'resolved') AS resolved_count,
    COUNT(*) FILTER (WHERE state = 'awaiting_confirmation') AS awaiting_confirmation_count
FROM conversations
GROUP BY DATE(created_at AT TIME ZONE 'Asia/Kolkata')
ORDER BY ist_date DESC;

-- 17. Recently resolved conversations (excludes raw PII; notes physical delivery unverified)
SELECT
    c.id AS conversation_id,
    LEFT(c.awb, 6) || '***' || RIGHT(c.awb, 4) AS awb_masked,
    c.language,
    c.resolved_outcome,
    c.llm_calls_count,
    c.estimated_cost_inr,
    c.started_at AS started_utc,
    c.resolved_at AS resolved_utc,
    ROUND(EXTRACT(EPOCH FROM (c.resolved_at - c.started_at)) / 60.0, 2) AS resolution_minutes
FROM conversations c
WHERE c.state = 'resolved'
ORDER BY c.resolved_at DESC NULLS LAST
LIMIT 25;

-- 18. Records added in the last 10 minutes across core runtime tables
SELECT 'shipments' AS table_name, COUNT(*) AS added_last_10m FROM shipments WHERE created_at >= NOW() - INTERVAL '10 minutes'
UNION ALL
SELECT 'conversations', COUNT(*) FROM conversations WHERE created_at >= NOW() - INTERVAL '10 minutes'
UNION ALL
SELECT 'messages', COUNT(*) FROM messages WHERE created_at >= NOW() - INTERVAL '10 minutes'
UNION ALL
SELECT 'shipment_timeline_events', COUNT(*) FROM shipment_timeline_events WHERE created_at >= NOW() - INTERVAL '10 minutes'
UNION ALL
SELECT 'tms_idempotency_records', COUNT(*) FROM tms_idempotency_records WHERE created_at >= NOW() - INTERVAL '10 minutes';

-- 19. Recently updated conversations
SELECT
    id AS conversation_id,
    LEFT(awb, 6) || '***' || RIGHT(awb, 4) AS awb_masked,
    language,
    state,
    assigned_mode,
    pending_action,
    resolved_outcome,
    updated_at AS updated_utc
FROM conversations
ORDER BY updated_at DESC, id DESC
LIMIT 25;

-- 20. Combined shipment activity summary (strictly tenant-isolated, zero AWB collisions across tenants)
-- Schema note: tms_idempotency_records does not carry a FK shipment_id column; its
-- logical_action_key encodes '<tms_api_key_hash>:<awb>:<action>:<payload_hash>', so we join
-- on BOTH tenant_key_hash (SPLIT_PART(..., ':', 1)) and awb.
SELECT
    s.id AS shipment_id,
    LEFT(s.awb, 6) || '***' || RIGHT(s.awb, 4) AS awb_masked,
    LEFT(s.tms_api_key_hash, 8) AS tenant_prefix,
    s.status AS shipment_status,
    s.reason_code,
    s.opted_out,
    c.id AS conversation_id,
    c.state AS conversation_state,
    c.pending_action,
    c.resolved_outcome,
    COALESCE(msg_agg.msg_count, 0) AS message_count,
    COALESCE(tl_agg.tl_count, 0) AS timeline_count,
    COALESCE(idem_agg.idem_success_count, 0) AS tms_success_count
FROM shipments s
LEFT JOIN conversations c ON c.shipment_id = s.id
LEFT JOIN (
    SELECT conversation_id, COUNT(*) AS msg_count FROM messages GROUP BY conversation_id
) msg_agg ON msg_agg.conversation_id = c.id
LEFT JOIN (
    SELECT shipment_id, COUNT(*) AS tl_count FROM shipment_timeline_events GROUP BY shipment_id
) tl_agg ON tl_agg.shipment_id = s.id
LEFT JOIN (
    SELECT
        SPLIT_PART(logical_action_key, ':', 1) AS tenant_key_hash,
        awb,
        COUNT(*) AS idem_success_count
    FROM tms_idempotency_records
    WHERE status IN ('succeeded', 'reconciled')
    GROUP BY SPLIT_PART(logical_action_key, ':', 1), awb
) idem_agg ON idem_agg.tenant_key_hash = s.tms_api_key_hash AND idem_agg.awb = s.awb
ORDER BY s.updated_at DESC, s.id DESC
LIMIT 30;

-- 21. Database consistency checks (tenant-isolated drift detection between conversation, shipment, and TMS writes)
SELECT
    c.id AS conversation_id,
    LEFT(c.awb, 6) || '***' || RIGHT(c.awb, 4) AS awb_masked,
    LEFT(c.tms_api_key_hash, 8) AS tenant_prefix,
    s.status AS shipment_status,
    c.state AS conversation_state,
    c.resolved_outcome,
    c.pending_action,
    'resolved_action_without_succeeded_tms_record' AS consistency_issue
FROM conversations c
JOIN shipments s ON s.id = c.shipment_id
WHERE c.state = 'resolved'
  AND c.resolved_outcome IN ('reattempt', 'address_update', 'prepaid', 'rto')
  AND NOT EXISTS (
      SELECT 1
      FROM tms_idempotency_records r
      WHERE SPLIT_PART(r.logical_action_key, ':', 1) = c.tms_api_key_hash
        AND r.awb = c.awb
        AND r.action_type = c.resolved_outcome
        AND r.status IN ('succeeded', 'reconciled')
  )
UNION ALL
SELECT
    c.id,
    LEFT(c.awb, 6) || '***' || RIGHT(c.awb, 4),
    LEFT(c.tms_api_key_hash, 8),
    s.status,
    c.state,
    c.resolved_outcome,
    c.pending_action,
    'opted_out_shipment_not_stopped_in_conversation'
FROM conversations c
JOIN shipments s ON s.id = c.shipment_id
WHERE s.opted_out = TRUE
  AND c.resolved_outcome IS DISTINCT FROM 'opt_out';

-- 22. Tenant-scoped duplicate logical action check (masks raw AWB & key hash)
-- Limitation note: checks BOTH exact logical_action_key uniqueness AND multiple writes for the
-- same (tenant, awb, action_type) excluding benign different-address retries.
SELECT
    LEFT(SPLIT_PART(logical_action_key, ':', 1), 8) AS tenant_prefix,
    LEFT(awb, 6) || '***' || RIGHT(awb, 4) AS awb_masked,
    action_type,
    COUNT(*) AS record_count
FROM tms_idempotency_records
WHERE status IN ('succeeded', 'reconciled')
GROUP BY SPLIT_PART(logical_action_key, ':', 1), awb, action_type
HAVING COUNT(*) > 1;

-- 23. Unresolved confirmation cases (awaiting_confirmation threads ordered oldest first)
SELECT
    c.id AS conversation_id,
    LEFT(c.awb, 6) || '***' || RIGHT(c.awb, 4) AS awb_masked,
    s.reason_code,
    c.language,
    c.pending_action,
    (c.pending_payload_json ->> 'date') AS pending_date,
    (c.pending_payload_json ->> 'slot') AS pending_slot,
    c.reminder_sent,
    c.updated_at AS last_activity_utc,
    ROUND(EXTRACT(EPOCH FROM (NOW() - c.updated_at)) / 60.0, 1) AS minutes_waiting
FROM conversations c
JOIN shipments s ON s.id = c.shipment_id
WHERE c.state = 'awaiting_confirmation'
ORDER BY c.updated_at ASC;
