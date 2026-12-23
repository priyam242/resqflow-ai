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
  resolved_count: number;
  actioned_count: number;
  actioned_pct: number | null;
  scheduled_reattempts_count?: number;
  address_updates_count?: number;
  prepaid_conversions_count?: number;
  confirmed_deliveries_count: number | null;
  confirmed_delivery_rate_pct: number | null;
  rescued_count: number | null;
  rescued_pct: number | null;
  rto_count: number;
  opted_out_count: number;
  human_escalated_count: number;
  contact_rate_pct: number | null;
  median_time_to_resolve_minutes: number | null;
  total_llm_calls: number;
  total_estimated_cost_inr: number;
  cost_per_actioned_shipment_inr?: number | null;
  cost_per_rescued_shipment_inr: number | null;
  cost_per_confirmed_rescued_shipment_inr?: number | null;
  estimated_ai_cost_note?: string;
  under_inr_10_threshold: boolean | null;
  inr_10_target_status?: string;
  gate_breakdown: Record<string, number>;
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

export interface ChatMessage {
  id: number;
  sender: string;
  text: string;
  intent_detected: string | null;
  resolution_source: string | null;
  created_at: string | null;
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
