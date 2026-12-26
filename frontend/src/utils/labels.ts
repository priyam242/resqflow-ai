export type BadgeTone = "neutral" | "emerald" | "indigo" | "amber" | "red" | "slate";

export const CUE_READABLE_LABELS: Record<string, string> = {
  ask_dispatch: "Delivery request",
  ask_reschedule: "Reschedule request",
  ask_later_try: "Try later request",
  ask_hold: "Hold shipment request",
  ask_cancel_or_return: "Cancel / return request",
  not_ordered_cue: "Unrecognized order claim",
  ask_online_payment: "Online / prepaid payment switch",
  ask_address_change: "Address change request",
  request_reschedule: "Reschedule request",
  request_address_change: "Address change request",
  request_prepaid: "Prepaid payment switch",
  request_rto: "Return / cancel request",
  time_after_sunset: "After sunset / evening preference",
  time_after_work: "After office / work preference",
  time_morning: "Morning preference",
  time_afternoon: "Afternoon preference",
  time_evening: "Evening preference",
  day_today: "Same day",
  day_tomorrow: "Next day",
  day_day_after: "Day after tomorrow",
  day_weekend: "Weekend preference",
  unavailable_now: "Temporarily unavailable",
  out_of_home: "Away from address",
  family_member_ref: "Alternate recipient",
  call_me_later: "Callback request",
  cash_not_ready: "COD cash unavailable",
  will_be_available: "Future availability confirmed",
  mentions_phone_redacted: "Contains redacted phone indicator",
  mentions_email_redacted: "Contains redacted contact indicator",
};

export function formatCueLabel(tag: string): string {
  return CUE_READABLE_LABELS[tag] || tag.replace(/_/g, " ");
}

export const LANGUAGE_NAMES: Record<string, string> = {
  en: "English",
  hi: "Hindi",
  hinglish: "Hinglish",
  ta: "Tamil",
};

export function formatLanguageLabel(code: string | null | undefined): string {
  if (!code) return "Unknown";
  return LANGUAGE_NAMES[code.toLowerCase()] || code.toUpperCase();
}

export const REASON_LABELS: Record<string, string> = {
  CUSTOMER_NOT_REACHABLE: "Customer Unreachable",
  ADDRESS_ISSUE: "Address Incomplete / Wrong",
  COD_NOT_READY: "Cash Not Ready",
  FUTURE_DELIVERY_REQUESTED: "Future Slot Requested",
  CUSTOMER_REFUSED: "Delivery Declined",
};

export function formatReasonLabel(code: string | null | undefined): string {
  if (!code) return "Unspecified";
  return REASON_LABELS[code] || code.replace(/_/g, " ");
}

export function getStatusMeta(status: string): { label: string; tone: BadgeTone } {
  const s = (status || "").toLowerCase();
  if (s === "escalated_no_reply") return { label: "Awaiting late reply", tone: "indigo" };
  if (s === "human_active") return { label: "Human mode", tone: "indigo" };
  if (["resolved", "reattempt_scheduled", "address_updated", "prepaid_link_sent", "succeeded", "reconciled"].includes(s)) {
    return { label: s.replace(/_/g, " "), tone: "emerald" };
  }
  if (["awaiting_confirmation", "processing_confirmation", "pending_approval", "pending"].includes(s)) {
    return { label: s.replace(/_/g, " "), tone: "amber" };
  }
  if (["opted_out", "opted_out_sync_pending", "escalated_abuse", "failed_permanent", "rejected"].includes(s)) {
    return { label: s.replace(/_/g, " "), tone: "red" };
  }
  if (["human_active", "escalated_no_reply", "awaiting_pincode", "awaiting_slot"].includes(s)) {
    return { label: s.replace(/_/g, " "), tone: "indigo" };
  }
  return { label: s ? s.replace(/_/g, " ") : "open", tone: "slate" };
}

export const ACTION_LABELS: Record<string, string> = {
  reattempt: "Schedule Reattempt",
  schedule_reattempt: "Schedule Reattempt",
  address_update: "Update Delivery Address",
  update_address: "Update Delivery Address",
  prepaid: "Switch to Prepaid",
  switch_prepaid: "Switch to Prepaid",
  rto: "Confirm RTO Return",
  cancel_order: "Confirm RTO Return",
};

export function formatActionLabel(action: string | null | undefined): string {
  if (!action) return "None";
  return ACTION_LABELS[action] || action.replace(/_/g, " ");
}

export const SOURCE_BADGE: Record<string, { label: string; tone: BadgeTone }> = {
  rule: { label: "Rules (Gate 1)", tone: "emerald" },
  approved_pattern: { label: "Pattern KB (Gate 2)", tone: "indigo" },
  llm: { label: "Gemini AI (Gate 3)", tone: "amber" },
  template: { label: "Template", tone: "slate" },
  human: { label: "Human Ops", tone: "neutral" },
};

export const TIMELINE_LABELS: Record<string, { title: string; tone: BadgeTone }> = {
  ndr_ingested: { title: "NDR Event Ingested", tone: "slate" },
  outreach_sent: { title: "Initial Outreach Sent", tone: "indigo" },
  reattempt_confirmed: { title: "Customer Confirmed Reattempt", tone: "emerald" },
  reattempt_executed: { title: "TMS Reattempt Scheduled", tone: "emerald" },
  address_update_confirmed: { title: "Customer Confirmed Address", tone: "emerald" },
  address_update_executed: { title: "TMS Address Updated", tone: "emerald" },
  prepaid_confirmed: { title: "Customer Confirmed Prepaid Switch", tone: "emerald" },
  prepaid_executed: { title: "TMS Payment Link Triggered", tone: "emerald" },
  rto_confirmed: { title: "Customer Confirmed RTO", tone: "red" },
  rto_executed: { title: "TMS RTO Recorded", tone: "red" },
  opt_out_local_persisted: { title: "Local Opt-Out Persisted (STOP)", tone: "red" },
  opt_out_recorded: { title: "TMS Opt-Out Synchronized", tone: "red" },
  opt_out_tms_sync_pending: { title: "TMS Opt-Out Sync Pending Retry", tone: "amber" },
  duplicate_confirmation_ignored: { title: "Duplicate Confirmation Blocked", tone: "slate" },
  concurrent_confirmation_blocked: { title: "Concurrent Turn Safely Held", tone: "amber" },
  insufficient_safe_cues_for_llm: { title: "External AI Skipped (Privacy Guard)", tone: "amber" },
  privacy_filter_blocked_llm: { title: "External AI Blocked (PII Guard)", tone: "amber" },
  human_requested: { title: "Human Support Requested", tone: "indigo" },
  human_takeover: { title: "Human Takeover Activated", tone: "indigo" },
  human_released: { title: "Returned to AI Handling", tone: "slate" },
  outbound_voice_call_initiated: { title: "Simulated IVR Voice Script Logged", tone: "indigo" },
  reminder_sent: { title: "Automated Single Reminder Sent", tone: "amber" },
  no_reply_escalated: { title: "Escalated (No Customer Reply)", tone: "indigo" },
};

export function formatIstTimestamp(iso: string | null | undefined): string {
  if (!iso) return "N/A";
  const d = new Date(iso);
  if (Number.isNaN(d.getTime())) return iso;
  return new Intl.DateTimeFormat("en-IN", {
    timeZone: "Asia/Kolkata",
    month: "short",
    day: "2-digit",
    hour: "2-digit",
    minute: "2-digit",
    hour12: true,
  }).format(d);
}

export function formatRelativeTime(iso: string | null | undefined): string {
  if (!iso) return "";
  const d = new Date(iso);
  if (Number.isNaN(d.getTime())) return "";
  const diffSec = Math.max(0, Math.floor((Date.now() - d.getTime()) / 1000));
  if (diffSec < 60) return "just now";
  const diffMin = Math.floor(diffSec / 60);
  if (diffMin < 60) return `${diffMin}m ago`;
  const diffHr = Math.floor(diffMin / 60);
  if (diffHr < 24) return `${diffHr}h ago`;
  const diffDays = Math.floor(diffHr / 24);
  return `${diffDays}d ago`;
}

export function getIstDatePlusDays(days: number): string {
  const now = new Date();
  const istMs = now.getTime() + 5.5 * 60 * 60 * 1000 + days * 86400 * 1000;
  return new Date(istMs).toISOString().slice(0, 10);
}
