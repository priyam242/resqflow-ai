export interface OpsAuthStatus {
  ops_auth_configured: boolean;
  app_env: string;
}

export interface RuntimeStatusResponse {
  app_env: string;
  ops_auth_configured: boolean;
  gemini_configured: boolean;
  gemini_model: string;
  gemini_model_source: string;
  tms_configured: boolean;
  tms_base_url_configured?: boolean;
  background_worker_enabled: boolean;
  webhook_enabled: boolean;
  database_dialect: string;
}

export interface OpsMetrics {
  total_shipments: number;
  contacted_count: number;
  customer_responded_count?: number;
  resolved_count: number;
  actioned_count: number;
  actioned_pct: number | null;
  scheduled_reattempts_count?: number;
  address_updates_count?: number;
  prepaid_conversions_count?: number;
  tms_write_success_count?: number;
  confirmed_deliveries_count: number | null;
  confirmed_delivery_rate_pct: number | null;
  rescued_count: number | null;
  rescued_pct: number | null;
  rto_count: number;
  opted_out_count: number;
  human_escalated_count: number;
  no_reply_waiting_count?: number;
  operator_replied_count?: number;
  human_intervention_rate_pct?: number | null;
  contact_rate_pct: number | null;
  median_time_to_resolve_minutes: number | null;
  total_llm_calls: number;
  successful_llm_replies_count?: number;
  total_estimated_cost_inr: number;
  cost_per_actioned_shipment_inr?: number | null;
  cost_per_rescued_shipment_inr: number | null;
  cost_per_confirmed_rescued_shipment_inr?: number | null;
  estimated_ai_cost_note?: string;
  rto_exposure_eligible_count?: number;
  rto_exposure_inr_low?: number | null;
  rto_exposure_inr_high?: number | null;
  rto_exposure_note?: string;
  under_inr_10_threshold: boolean | null;
  inr_10_target_status?: string;
  gate_breakdown: Record<string, number>;
  status_breakdown?: Record<string, number>;
  reason_breakdown?: Record<string, number>;
  language_breakdown?: Record<string, number>;
  activity_trend?: Array<{ date: string; received: number; actioned: number; rto: number }>;
  recovery_milestones?: {
    ndr_received: number;
    customer_contacted: number;
    customer_responded: number;
    recovery_action_confirmed: number;
    tms_write_successful: number;
    physical_delivery_confirmed: number | null;
  };
}

export interface ConversationSummary {
  id: string;
  awb: string;
  brand: string | null;
  reason_code: string | null;
  language: string | null;
  state: string;
  assigned_mode: string;
  resolved_outcome: string | null;
  reminder_sent: boolean;
  llm_calls_count: number;
  estimated_cost_inr: number;
  shipment_status: string;
  opted_out: boolean;
  cod_amount: number | null;
  city: string | null;
  pincode: string | null;
  customer_phone_masked: string;
  last_message_preview: string;
  updated_at: string | null;
}

export interface DecisionExplanation {
  language?: string | null;
  intent_detected?: string | null;
  decision_source?: string | null;
  proposed_action?: string | null;
  confirmation_status?: string | null;
  validated_date?: string | null;
  validated_slot?: string | null;
  proposal_version?: number | null;
  missing_information?: string[] | null;
  safety_validation?: string | null;
  pincode_validation?: string | null;
  serviceability_result?: string | null;
  brand_policy_restriction?: string | null;
  human_takeover_active?: boolean;
  tms_sync_result?: string | null;
  duplicate_protection?: string | null;
  estimated_cost_inr?: number | null;
}

export interface DemoSessionSnapshot {
  session_id: string;
  engine_mode: string;
  conversations: ConversationSummary[];
  details: Record<string, ConversationDetail>;
  metrics: OpsMetrics;
}

export interface ChatMessage {
  id: number;
  sender: string;
  text: string;
  intent_detected: string | null;
  resolution_source: string | null;
  created_at: string | null;
  decision_explanation?: DecisionExplanation | null;
}

export interface IntegrationsHealthResponse {
  checked_at: string;
  is_demo?: boolean;
  database: {
    provider: string;
    dialect: string;
    configured: boolean;
    connected: boolean;
    status: string;
    latency_ms: number | null;
    last_verified_at: string | null;
    error_category: string | null;
  };
  gemini: {
    configured: boolean;
    model: string | null;
    model_source: string | null;
    status: string;
    stale: boolean;
    last_attempted_at: string | null;
    last_success_at: string | null;
    last_failure_at: string | null;
    total_recorded_attempts: number;
    verified_successful_calls?: number;
    successful_calls: number;
    failed_calls: number;
    rate_limited_calls: number;
    historical_invocations_db?: number;
    fallback_invocations_db: number;
    successful_ai_replies_db: number;
    non_reply_or_rejected_calls_db?: number;
    estimated_cost_inr: number;
    last_error_category: string | null;
    telemetry_note: string;
  };
  tms: {
    base_url_configured: boolean;
    default_tenant_key_configured: boolean;
    per_request_judge_keys_supported: boolean;
    read_connectivity: {
      status: string;
      stale: boolean;
      last_success_at: string | null;
      last_attempt_at: string | null;
      recent_failures: number;
      retry_count: number;
      last_rate_limit_at: string | null;
      last_error_category: string | null;
    };
    write_connectivity: {
      status: string;
      stale: boolean;
      last_success_at: string | null;
      last_attempt_at: string | null;
      persisted_succeeded_writes: number;
      persisted_failed_or_pending_writes: number;
      recent_failures: number;
      retry_count: number;
      last_rate_limit_at: string | null;
      last_error_category: string | null;
    };
    reconciliation: {
      status: string;
      stale: boolean;
      last_success_at: string | null;
      persisted_reconciled_count: number;
    };
  };
  scheduler: {
    automation_method: string;
    internal_worker_enabled: boolean;
    internal_worker_status: string;
    external_trigger_configured: boolean;
    configured_schedule: string;
    status: string;
    stale: boolean;
    last_request_at: string | null;
    last_success_at: string | null;
    last_duration_ms: number | null;
    last_trigger_source: string;
    last_error_category: string | null;
    concurrency_mode: string;
    last_counts: {
      ndrs_fetched: number | null;
      new_ndrs: number | null;
      existing_ndrs: number | null;
      outreach_started: number | null;
      reminders_sent: number | null;
      human_escalations: number | null;
      failures: number | null;
    };
  };
  ingestion: {
    mode: string;
    polling_status: string;
    last_successful_polling_at: string | null;
    webhook_enabled: boolean;
    webhook_status: string;
  };
}

export interface TimelineEvent {
  id: number;
  event_type: string;
  actor: string;
  summary: string;
  metadata: Record<string, unknown> | null;
  created_at: string | null;
}

export interface IdempotencyRecord {
  id: number;
  idempotency_key: string;
  action_type: string;
  endpoint: string;
  status: string;
  execution_state?: string | null;
  http_status: number | null;
  attempt_count: number;
  created_at: string | null;
}

export interface ConversationDetail {
  conversation: {
    id: string;
    awb: string;
    language: string | null;
    state: string;
    assigned_mode: string;
    reminder_sent: boolean;
    pending_action: string | null;
    retry_slot?: { date: string; slot: "morning" | "afternoon" | "evening" } | null;
    state_version?: number;
    resolved_outcome: string | null;
    llm_calls_count: number;
    estimated_cost_inr: number;
    started_at: string | null;
    resolved_at: string | null;
  };
  shipment: {
    id: number;
    awb: string;
    ndr_id: string | null;
    brand: string | null;
    reason_code: string | null;
    courier_remark: string;
    attempt_no: number;
    payment_mode: string | null;
    cod_amount: number | null;
    customer_name_masked: string;
    customer_phone_masked: string;
    preferred_language: string | null;
    address_masked: string;
    city: string | null;
    pincode: string | null;
    status: string;
    opted_out: boolean;
  };
  messages: ChatMessage[];
  timeline: TimelineEvent[];
  idempotency_records: IdempotencyRecord[];
}

export interface VoiceCallResult {
  status: string;
  awb: string;
  language: string;
  ivr_script: string;
  dtmf_options: Array<{ key: string; action: string }>;
}

export interface ApprovedPatternItem {
  id: number;
  pattern_text: string;
  language: string;
  intent: string;
  slots: Record<string, unknown> | null;
  approved_by: string;
  usage_count: number;
  is_active: boolean;
  created_at?: string | null;
}

export interface PatternCandidateItem {
  id: number;
  scrubbed_sample: string;
  proposed_pattern: string;
  language: string;
  proposed_intent: string;
  slots: Record<string, unknown> | null;
  status: string;
  reviewed_by: string | null;
  created_at?: string | null;
  duplicate_of_id?: number | null;
  occurrence_count?: number;
}

export interface PatternListResponse {
  approved: ApprovedPatternItem[];
  candidates: PatternCandidateItem[];
  available_cue_tags?: string[];
}

export interface BrandPolicy {
  brand: string;
  tone: string;
  allowed_actions: string[];
  languages: string[];
}

export interface EvalSummaryResponse {
  eval_report: {
    total_conversations: number;
    passed_conversations: number;
    overall_accuracy_pct: number;
    per_action_accuracy_pct: Record<string, number>;
    per_language_accuracy_pct: Record<string, number>;
    gate_resolution_breakdown_pct: Record<string, number>;
    actioned_shipments_count?: number;
    scheduled_reattempts_count?: number;
    address_updates_count?: number;
    prepaid_conversions_count?: number;
    rto_confirmations_count?: number;
    opt_outs_count?: number;
    human_escalations_count?: number;
    confirmed_deliveries_count?: number | null;
    confirmed_rescued_shipments_count?: number | null;
    rescued_shipments_count: number | null;
    total_estimated_cost_inr: number;
    cost_per_actioned_shipment_inr?: number | null;
    cost_per_confirmed_rescued_shipment_inr?: number | null;
    avg_cost_per_rescued_shipment_inr: number | null;
    under_inr_10_threshold: boolean | null;
    inr_10_target_status?: string;
    double_booking_count: number;
    is_simulated_offline?: boolean;
    ai_cost_note?: string;
  } | null;
  dataset_profile: Record<string, unknown> | null;
}

export interface CustomerSelection {
  language?: "en" | "hi" | "hinglish" | "ta";
  address?: { line1: string; landmark: string; city: string; pincode: string };
  choice: "schedule" | "return" | "prepaid" | "address" | "agent" | "stop" | "accept" | "decline";
  revision: number;
  day?: string;
  slot?: string;
  target?: string;
}
