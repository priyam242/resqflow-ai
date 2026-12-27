import type { CustomerSelection } from "../../types";
import { QuickReplies } from "./QuickReplies";
import React, { useEffect, useRef, useState } from "react";
import {
  AlertCircle,
  Bot,
  Check,
  ChevronDown,
  ChevronUp,
  HelpCircle,
  Languages,
  MessageSquare,
  PanelRight,
  PhoneCall,
  Send,
  ShieldAlert,
  User,
  UserCog,
} from "lucide-react";
import type { ConversationDetail, DecisionExplanation, VoiceCallResult } from "../../types";
import {
  SOURCE_BADGE,
  formatIstTimestamp,
  formatLanguageLabel,
  formatReasonLabel,
  getStatusMeta,
} from "../../utils/labels";
import { Badge } from "../ui/Badge";

interface ChatThreadProps {
  detail: ConversationDetail | null;
  busy: boolean;
  opsInput: string;
  opsAction: string;
  opsReattemptDate: string;
  opsReattemptSlot: "morning" | "afternoon" | "evening";
  opsAddrLine1: string;
  opsAddrLandmark: string;
  opsAddrCity: string;
  opsAddrPincode: string;
  opsConfirmPending: boolean;
  voicePreview: VoiceCallResult | null;
  onSendSimulatedCustomerReply: (selection: CustomerSelection) => void;
  onOpsInputChange: (v: string) => void;
  onOpsActionChange: (v: string) => void;
  onOpsReattemptDateChange: (v: string) => void;
  onOpsReattemptSlotChange: (v: "morning" | "afternoon" | "evening") => void;
  onOpsAddrLine1Change: (v: string) => void;
  onOpsAddrLandmarkChange: (v: string) => void;
  onOpsAddrCityChange: (v: string) => void;
  onOpsAddrPincodeChange: (v: string) => void;
  onCancelOpsConfirm: () => void;
  onSendOpsMessage: (confirmed?: boolean) => void;
  onTakeoverToggle: () => void;
  onSimulateVoiceCall: () => void;
  onOpenMobileDetails?: () => void;
}

export const ChatThread: React.FC<ChatThreadProps> = ({
  detail,
  busy,
  opsInput,
  opsAction,
  opsReattemptDate,
  opsReattemptSlot,
  opsAddrLine1,
  opsAddrLandmark,
  opsAddrCity,
  opsAddrPincode,
  opsConfirmPending,
  voicePreview,
  onSendSimulatedCustomerReply,
  onOpsInputChange,
  onOpsActionChange,
  onOpsReattemptDateChange,
  onOpsReattemptSlotChange,
  onOpsAddrLine1Change,
  onOpsAddrLandmarkChange,
  onOpsAddrCityChange,
  onOpsAddrPincodeChange,
  onCancelOpsConfirm,
  onSendOpsMessage,
  onTakeoverToggle,
  onSimulateVoiceCall,
  onOpenMobileDetails,
}) => {
  type ChatLanguage = NonNullable<CustomerSelection["language"]>;
  const [draftLanguage, setDraftLanguage] = useState<{ id: string; revision?: number; language: ChatLanguage }>();
  const scrollContainerRef = useRef<HTMLDivElement | null>(null);
  const lastConvIdRef = useRef<string | null>(null);
  const lastMsgCountRef = useRef<number>(0);
  const [expandedExplanationIds, setExpandedExplanationIds] = useState<Record<number, boolean>>({});

  const toggleExplanation = (msgId: number) => {
    setExpandedExplanationIds((prev) => ({ ...prev, [msgId]: !prev[msgId] }));
  };

  useEffect(() => {
    const el = scrollContainerRef.current;
    const convId = detail?.conversation.id ?? null;
    const msgLen = detail?.messages.length ?? 0;
    if (!el || !convId) return;
    const switchedConv = lastConvIdRef.current !== convId;
    const grewMessages = msgLen > lastMsgCountRef.current;
    lastConvIdRef.current = convId;
    lastMsgCountRef.current = msgLen;
    if (switchedConv || grewMessages) {
      el.scrollTop = el.scrollHeight;
    }
  }, [detail?.conversation.id, detail?.messages.length]);

  if (!detail) {
    return (
      <section className="flex h-[420px] flex-col items-center justify-center rounded-xl border border-slate-200 bg-white p-8 text-center shadow-sm dark:border-slate-800 dark:bg-slate-900 lg:h-full lg:min-h-0">
        <MessageSquare className="h-9 w-9 text-slate-300 dark:text-slate-600" />
        <h3 className="mt-3 text-sm font-semibold text-slate-900 dark:text-white">
          Select a shipment conversation
        </h3>
        <p className="mt-1 max-w-sm text-xs text-slate-500 dark:text-slate-400">
          Choose an item from the Shipment Queue to inspect customer messages, pending
          confirmations, human takeover controls, and TMS sync records.
        </p>
      </section>
    );
  }

  const { conversation: conv, shipment: ship, messages } = detail;
  const stateMeta = getStatusMeta(conv.state);
  const replyLanguage = draftLanguage?.id === conv.id && draftLanguage.revision === conv.state_version
    ? draftLanguage.language : undefined;
  const language = replyLanguage ?? conv.language ?? "en";
  const lateReply = conv.state === "escalated_no_reply" && conv.resolved_outcome === "no_reply" && !ship.opted_out;
  const isHumanMode = conv.assigned_mode === "human";

  // An inferred outreach locale is not a customer selection.
  const closed = Boolean(ship.opted_out) || conv.state === "resolved" ||
    (!lateReply && Boolean(conv.resolved_outcome) && !isHumanMode);
  const needsLanguage = !closed && !replyLanguage && !messages.some(m => m.sender === "customer");
  const languagePicker = (
              <label className="inline-flex items-center gap-1 rounded-md border border-slate-300 bg-white px-2 text-xs font-medium text-slate-700 focus-within:ring-2 focus-within:ring-indigo-500 dark:border-slate-600 dark:bg-slate-800 dark:text-slate-100">
                <Languages aria-hidden="true" className="h-3.5 w-3.5" />
                <select aria-label="Chat language" title="Applies to the next customer choice and agent reply"
                  className="h-8 cursor-pointer bg-white outline-none disabled:opacity-60 dark:bg-slate-800"
                  disabled={busy}
                  value={needsLanguage ? "" : language}
                  onChange={e => setDraftLanguage({id: conv.id, revision: conv.state_version, language: e.target.value as ChatLanguage})}>
                  {needsLanguage && <option value="" disabled>Select language / भाषा चुनें / மொழி</option>}
                  <option value="en">English</option>
                  <option value="hi">हिन्दी</option>
                  <option value="hinglish">Hinglish</option>
                  <option value="ta">தமிழ்</option>
                </select>
              </label>
  );
  const outcome = ({rto:"Return to seller confirmed", reattempt:"Delivery reattempt scheduled",
    address_update:"Address updated", prepaid:"Payment link requested"} as Record<string,string>)[conv.resolved_outcome ?? ""];

  const handleComposerKeyDown = (
    e: React.KeyboardEvent<HTMLTextAreaElement>,
    submitFn: () => void
  ) => {
    // Ignore IME composition commits (e.g. Hindi/Tamil virtual/IME keyboards)
    if (e.nativeEvent.isComposing || e.keyCode === 229) {
      return;
    }
    if (e.key === "Enter" && !e.shiftKey) {
      e.preventDefault();
      if (!busy) submitFn();
    }
  };

  return (
    <section
      aria-label="Customer conversation workspace"
      data-testid="chat-thread-panel"
      className="flex h-full min-h-0 flex-col overflow-hidden rounded-xl border border-slate-200 bg-white shadow-sm dark:border-slate-800 dark:bg-slate-900"
    >
      {/* Header Bar */}
      <div className="shrink-0 border-b border-slate-200 px-3.5 py-2.5 dark:border-slate-800">
        <div className="flex flex-wrap items-center justify-between gap-2">
          <div className="min-w-0">
            <div className="flex flex-wrap items-center gap-2">
              <span className="truncate font-mono text-sm font-semibold text-slate-900 dark:text-white">
                {conv.awb}
              </span>
              {!closed && !needsLanguage && languagePicker}
              {lateReply ? <Badge tone="indigo">Awaiting late reply</Badge> : <>
                {conv.state !== "human_active" && conv.state !== "resolved" &&
                  <Badge tone={isHumanMode ? "indigo" : "emerald"}>{isHumanMode ? "Human Mode" : "AI Mode"}</Badge>}
                <Badge tone={stateMeta.tone}>{stateMeta.label}</Badge>
              </>}
            </div>
            <div className="mt-0.5 text-[11px] text-slate-500 dark:text-slate-400">
              {ship.brand || "Brand"} · {formatReasonLabel(ship.reason_code)}
              {ship.cod_amount ? ` · COD ₹${ship.cod_amount}` : ""}
            </div>
          </div>

          <div className="flex flex-wrap items-center gap-1.5">
            {onOpenMobileDetails && (
              <button
                type="button"
                onClick={onOpenMobileDetails}
                className="inline-flex items-center gap-1 rounded-lg border border-slate-200 px-2.5 py-1.5 text-xs font-medium text-slate-700 hover:bg-slate-50 dark:border-slate-700 dark:text-slate-200 dark:hover:bg-slate-800 xl:hidden"
              >
                <PanelRight className="h-3.5 w-3.5" />
                <span>Details</span>
              </button>
            )}
            {!closed && <>
            <button
              type="button"
              disabled={busy || ship.opted_out}
              onClick={onSimulateVoiceCall}
              title="Generates localized IVR voice fallback script & DTMF preview (simulated — no live telephony call)"
              className="inline-flex items-center gap-1.5 rounded-lg border border-slate-200 px-2.5 py-1.5 text-xs font-medium text-slate-700 hover:bg-slate-50 disabled:opacity-45 dark:border-slate-700 dark:text-slate-200 dark:hover:bg-slate-800"
            >
              <PhoneCall className="h-3.5 w-3.5 text-indigo-600 dark:text-indigo-400" />
              <span>Voice Call (Sim)</span>
            </button>
            <button
              type="button"
              disabled={busy}
              onClick={onTakeoverToggle}
              className={`inline-flex items-center gap-1.5 rounded-lg px-2.5 py-1.5 text-xs font-semibold transition disabled:opacity-50 ${
                isHumanMode
                  ? "border border-emerald-300 bg-emerald-50 text-emerald-800 hover:bg-emerald-100 dark:border-emerald-800 dark:bg-emerald-950/40 dark:text-emerald-300"
                  : "bg-[#0F172A] text-white hover:bg-slate-800 dark:bg-indigo-600 dark:hover:bg-indigo-500"
              }`}
            >
              <UserCog className="h-3.5 w-3.5" />
              <span>{isHumanMode ? "Release to AI" : "Take Over"}</span>
            </button>
            </>}
          </div>
        </div>

        {/* Simulated IVR Voice Call Drawer */}
        {!closed && voicePreview && (
          <div className="mt-2.5 rounded-lg border border-indigo-200 bg-indigo-50/70 p-2.5 text-xs text-indigo-950 dark:border-indigo-900/60 dark:bg-indigo-950/30 dark:text-indigo-200">
            <div className="flex items-center justify-between gap-2 font-semibold">
              <span>
                IVR Voice Script Simulation ({formatLanguageLabel(voicePreview.language)}) — No Live
                Telephony Call
              </span>
              <span className="text-[10px] uppercase tracking-wider text-indigo-600 dark:text-indigo-400">
                Simulated
              </span>
            </div>
            <p className="mt-1 text-[11px] leading-5">{voicePreview.ivr_script}</p>
            <div className="mt-1.5 flex flex-wrap gap-1.5">
              {voicePreview.dtmf_options.map((opt) => (
                <span
                  key={opt.key}
                  className="rounded border border-indigo-200 bg-white px-2 py-0.5 text-[10px] font-medium text-indigo-800 dark:border-indigo-800 dark:bg-slate-900 dark:text-indigo-300"
                >
                  Press {opt.key}: {opt.action}
                </span>
              ))}
            </div>
          </div>
        )}

        {ship.opted_out && (
          <div className="mt-2.5 flex items-center gap-2 rounded-lg border border-red-200 bg-red-50 px-3 py-2 text-xs text-red-800 dark:border-red-900/60 dark:bg-red-950/30 dark:text-red-300">
            <ShieldAlert className="h-4 w-4 shrink-0" />
            <span>Customer opted out (STOP). Outbound automation and manual TMS actions are blocked.</span>
          </div>
        )}
      </div>

      {/* Scrollable Chat History Canvas */}
      <div
        ref={scrollContainerRef}
        data-testid="chat-message-history"
        className="rq-scroll min-h-0 flex-1 space-y-3 overflow-y-auto bg-[#F8FAFC] p-3.5 dark:bg-[#0B1120]/70"
      >
        {messages.map((m) => {
          const isCust = m.sender === "customer";
          const isOps = m.sender === "ops";
          const sourceMeta = !isCust && m.resolution_source ? SOURCE_BADGE[m.resolution_source] : null;
          return (
            <div
              key={m.id}
              className={`flex flex-col ${isCust ? "items-start" : "items-end"}`}
            >
              <div
                className={`max-w-[85%] rounded-2xl px-3.5 py-2.5 text-[13px] leading-relaxed shadow-sm sm:max-w-[76%] ${
                  isCust
                    ? "rounded-tl-sm border border-slate-200 bg-white text-slate-900 dark:border-slate-700 dark:bg-slate-800 dark:text-slate-100"
                    : isOps
                    ? "rounded-tr-sm border border-indigo-200 bg-indigo-50 text-indigo-950 dark:border-indigo-800/70 dark:bg-indigo-950/60 dark:text-indigo-100"
                    : "rounded-tr-sm bg-[#0F172A] text-white dark:bg-slate-700"
                }`}
              >
                <div className="mb-1 flex flex-wrap items-center justify-between gap-2 text-[10px]">
                  <span
                    className={`inline-flex items-center gap-1 font-semibold uppercase tracking-wide ${
                      isCust
                        ? "text-slate-500 dark:text-slate-400"
                        : isOps
                        ? "text-indigo-700 dark:text-indigo-300"
                        : "text-slate-300"
                    }`}
                  >
                    {isCust ? (
                      <>
                        <User className="h-3 w-3" /> Customer
                      </>
                    ) : isOps ? (
                      <>
                        <UserCog className="h-3 w-3" /> Human Operator
                      </>
                    ) : (
                      <>
                        <Bot className="h-3 w-3" /> AI Agent
                      </>
                    )}
                  </span>

                  <div className="flex items-center gap-1.5">
                    {sourceMeta && !isOps && m.resolution_source !== "template" && (
                      <Badge tone={sourceMeta.tone} className="py-0 text-[10px]">
                        {sourceMeta.label}
                      </Badge>
                    )}
                    {m.created_at && (
                      <span
                        className={
                          isCust || isOps
                            ? "text-slate-400 dark:text-slate-500"
                            : "text-slate-400"
                        }
                      >
                        {formatIstTimestamp(m.created_at)}
                      </span>
                    )}
                  </div>
                </div>
                <div className="whitespace-pre-wrap break-words">{m.text}</div>

                {/* Expandable AI Decision Explanation ("Why this decision?") */}
                {!isCust && !isOps && m.decision_explanation && m.resolution_source !== "template" && (
                  <div className="mt-2 border-t border-white/15 pt-1.5 dark:border-slate-600/50">
                    <button
                      type="button"
                      onClick={() => toggleExplanation(m.id)}
                      aria-expanded={Boolean(expandedExplanationIds[m.id])}
                      className={`inline-flex items-center gap-1 text-[10px] font-medium underline-offset-2 hover:underline focus-visible:outline-none focus-visible:ring-1 focus-visible:ring-indigo-400 ${
                        isOps
                          ? "text-indigo-700 dark:text-indigo-300"
                          : "text-slate-300 hover:text-white"
                      }`}
                    >
                      <HelpCircle className="h-3 w-3" />
                      <span>Why this decision?</span>
                      {expandedExplanationIds[m.id] ? (
                        <ChevronUp className="h-3 w-3" />
                      ) : (
                        <ChevronDown className="h-3 w-3" />
                      )}
                    </button>

                    {expandedExplanationIds[m.id] && (
                      <DecisionExplanationBox explanation={m.decision_explanation} isOps={isOps} />
                    )}
                  </div>
                )}
              </div>
            </div>
          );
        })}
      </div>

      {/* Sticky Composer Footer */}
      <div
        data-testid="chat-composer-footer"
        className="max-h-[60%] shrink-0 space-y-2 overflow-y-auto border-t border-slate-200 bg-white p-2.5 dark:border-slate-800 dark:bg-slate-900 sm:p-3"
      >
        {isHumanMode && !closed && (
          <details key={conv.id + conv.state} open={!lateReply} className="group">
            <summary className="cursor-pointer text-xs font-semibold text-indigo-700 dark:text-indigo-300">Operator tools</summary>
          <div className="mt-2 space-y-2 rounded-lg border border-indigo-200 bg-indigo-50/50 p-2.5 dark:border-indigo-900/50 dark:bg-indigo-950/20">
            {(() => {
              const latestRec = detail.idempotency_records[detail.idempotency_records.length - 1];
              const execState = latestRec?.execution_state;
              if (execState === "UNKNOWN_OUTCOME") {
                return (
                  <div className="rounded-md border border-amber-300 bg-amber-50 px-2.5 py-1.5 text-[11px] text-amber-950 dark:border-amber-800 dark:bg-amber-950/40 dark:text-amber-200">
                    <strong>Pending External Verification:</strong> Last TMS write timed out — verify shipment status before retrying. Sending &ldquo;Message only&rdquo; will not resolve or mutate TMS.
                  </div>
                );
              }
              if (execState === "RETRYABLE_FAILURE") {
                return (
                  <div className="rounded-md border border-amber-300 bg-amber-50 px-2.5 py-1.5 text-[11px] text-amber-950 dark:border-amber-800 dark:bg-amber-950/40 dark:text-amber-200">
                    <strong>Temporary TMS Error{latestRec?.http_status ? ` (HTTP ${latestRec.http_status})` : ""}:</strong> Unverified after {latestRec?.attempt_count ?? 1} attempts. {conv.retry_slot
                      ? `Choose Schedule Reattempt to check the original slot (${conv.retry_slot.date}, ${conv.retry_slot.slot} IST) before retrying.`
                      : "Check shipment status before retrying."} Message only sends chat.
                  </div>
                );
              }
              if (conv.pending_action) {
                return (
                  <div className="rounded-md border border-indigo-200 bg-white/75 px-2.5 py-1 text-[11px] text-indigo-900 dark:border-indigo-800/60 dark:bg-slate-900/60 dark:text-indigo-200">
                    <strong>Pending Action ({conv.pending_action.replace(/_/g, " ")}):</strong> &ldquo;Message only&rdquo; replies without executing TMS or resolving the thread.
                  </div>
                );
              }
              return null;
            })()}
            <div className="flex flex-wrap items-center justify-between gap-2">
              <span className="text-[11px] font-semibold text-indigo-950 dark:text-indigo-200">
                Human Operator Reply & Verified TMS Action
              </span>
              <select
                value={opsAction}
                disabled={busy || ship.opted_out}
                onChange={(e) => {
                  onOpsActionChange(e.target.value);
                  onCancelOpsConfirm();
                }}
                aria-label="Select manual TMS action"
                className="rounded-lg border border-indigo-200 bg-white px-2.5 py-1 text-xs text-slate-800 focus:border-indigo-500 focus:outline-none dark:border-indigo-800 dark:bg-slate-800 dark:text-slate-200"
              >
                <option value="">Message only (no TMS write)</option>
                <option value="reattempt">Schedule Reattempt</option>
                <option value="address_update">Update Address</option>
                <option value="prepaid">Switch Prepaid</option>
                <option value="rto">Confirm RTO</option>
              </select>
            </div>

            {opsAction === "reattempt" && (
              <div className="grid grid-cols-1 gap-2 sm:grid-cols-2">
                <input
                  type="date"
                  disabled={!!conv.retry_slot}
                  value={opsReattemptDate}
                  onChange={(e) => {
                    onOpsReattemptDateChange(e.target.value);
                    onCancelOpsConfirm();
                  }}
                  aria-label="Reattempt date (IST)"
                  className="rounded-lg border border-indigo-200 bg-white px-2.5 py-1.5 text-xs dark:border-indigo-800 dark:bg-slate-800"
                />
                <select
                  disabled={!!conv.retry_slot}
                  value={opsReattemptSlot}
                  onChange={(e) => {
                    onOpsReattemptSlotChange(
                      e.target.value as "morning" | "afternoon" | "evening"
                    );
                    onCancelOpsConfirm();
                  }}
                  aria-label="Reattempt delivery slot"
                  className="rounded-lg border border-indigo-200 bg-white px-2.5 py-1.5 text-xs dark:border-indigo-800 dark:bg-slate-800"
                >
                  <option value="morning">Morning</option>
                  <option value="afternoon">Afternoon</option>
                  <option value="evening">Evening</option>
                </select>
              </div>
            )}

            {opsAction === "address_update" && (
              <div className="grid grid-cols-1 gap-2 sm:grid-cols-2">
                <input
                  type="text"
                  value={opsAddrLine1}
                  onChange={(e) => {
                    onOpsAddrLine1Change(e.target.value);
                    onCancelOpsConfirm();
                  }}
                  placeholder="Address line 1"
                  className="rounded-lg border border-indigo-200 bg-white px-2.5 py-1.5 text-xs dark:border-indigo-800 dark:bg-slate-800"
                />
                <input
                  type="text"
                  value={opsAddrLandmark}
                  onChange={(e) => {
                    onOpsAddrLandmarkChange(e.target.value);
                    onCancelOpsConfirm();
                  }}
                  placeholder="Landmark"
                  className="rounded-lg border border-indigo-200 bg-white px-2.5 py-1.5 text-xs dark:border-indigo-800 dark:bg-slate-800"
                />
                <input
                  type="text"
                  value={opsAddrCity}
                  onChange={(e) => {
                    onOpsAddrCityChange(e.target.value);
                    onCancelOpsConfirm();
                  }}
                  placeholder="City"
                  className="rounded-lg border border-indigo-200 bg-white px-2.5 py-1.5 text-xs dark:border-indigo-800 dark:bg-slate-800"
                />
                <input
                  type="text"
                  value={opsAddrPincode}
                  onChange={(e) => {
                    onOpsAddrPincodeChange(e.target.value);
                    onCancelOpsConfirm();
                  }}
                  placeholder="6-digit Pincode"
                  maxLength={6}
                  className="rounded-lg border border-indigo-200 bg-white px-2.5 py-1.5 text-xs dark:border-indigo-800 dark:bg-slate-800"
                />
              </div>
            )}

            {opsConfirmPending && opsAction && (
              <div className="flex flex-wrap items-center justify-between gap-2 rounded-lg border border-amber-300 bg-amber-50 px-2.5 py-2 text-[11px] text-amber-950 dark:border-amber-800 dark:bg-amber-950/40 dark:text-amber-200">
                <span className="inline-flex items-center gap-1.5 font-medium">
                  <AlertCircle className="h-3.5 w-3.5 text-amber-700" />
                  Confirm live TMS write-back for {opsAction.replace(/_/g, " ")}?
                </span>
                <div className="flex items-center gap-1.5">
                  <button
                    type="button"
                    disabled={busy}
                    onClick={onCancelOpsConfirm}
                    className="rounded-md border border-slate-300 bg-white px-2 py-1 text-[11px] font-medium text-slate-700 dark:border-slate-700 dark:bg-slate-800 dark:text-slate-200"
                  >
                    Cancel
                  </button>
                  <button
                    type="button"
                    disabled={busy}
                    onClick={() => onSendOpsMessage(true)}
                    className="inline-flex items-center gap-1 rounded-md bg-amber-700 px-2.5 py-1 text-[11px] font-semibold text-white hover:bg-amber-800"
                  >
                    <Check className="h-3 w-3" />
                    Confirm & Execute
                  </button>
                </div>
              </div>
            )}

            <div className="flex items-end gap-2">
              <textarea
                rows={1}
                value={opsInput}
                onChange={(e) => onOpsInputChange(e.target.value)}
                onKeyDown={(e) => handleComposerKeyDown(e, () => onSendOpsMessage(false))}
                placeholder="Write operator reply (Enter to send)..."
                className="min-h-[38px] flex-1 resize-none rounded-lg border border-indigo-200 bg-white px-3 py-2 text-xs text-slate-900 focus:border-indigo-500 focus:outline-none dark:border-indigo-800 dark:bg-slate-800 dark:text-white"
              />
              <button
                type="button"
                disabled={busy || (!opsInput.trim() && !opsAction)}
                onClick={() => onSendOpsMessage(false)}
                className="inline-flex h-9 shrink-0 items-center gap-1.5 rounded-lg bg-indigo-600 px-3.5 text-xs font-semibold text-white hover:bg-indigo-700 disabled:opacity-50"
              >
                <Send className="h-3.5 w-3.5" />
                <span>{opsAction ? "Review Action" : "Send Ops"}</span>
              </button>
            </div>
          </div>
          </details>
        )}

        {closed ? (
          <p role="status" className="text-sm font-medium text-slate-600 dark:text-slate-300">
            {ship.opted_out ? "Notifications stopped" : outcome ?? "Conversation closed"} · Read only
          </p>
        ) : needsLanguage ? (
          <div className="flex flex-wrap items-center gap-2">
            <span className="text-xs font-semibold text-slate-600 dark:text-slate-300">Choose your chat language</span>
            {languagePicker}
          </div>
        ) : <QuickReplies key={JSON.stringify([conv.id, conv.state, conv.state_version, conv.pending_action])}
          disabled={busy} revision={conv.state_version} language={language}
          inactive={!lateReply && isHumanMode}
          optedOut={Boolean(ship.opted_out)}
          pending={conv.state === "awaiting_confirmation" ? conv.pending_action : null}
          send={choice => onSendSimulatedCustomerReply(replyLanguage ? {...choice, language: replyLanguage} : choice)} />}
      </div>
    </section>
  );
};

const SOURCE_HUMAN_LABELS: Record<string, string> = {
  rule: "Deterministic rules (Gate 1)",
  approved_pattern: "Human-approved KB pattern (Gate 2)",
  llm: "Privacy-safe Gemini cues (Gate 3)",
  guardrail: "Safety & STOP guardrail shield",
  template: "Localized response template",
  human: "Human operator",
};

const DecisionExplanationBox: React.FC<{
  explanation?: DecisionExplanation | null;
  isOps: boolean;
}> = ({ explanation, isOps }) => {
  const boxCls = isOps
    ? "mt-1.5 rounded-lg border border-indigo-200 bg-white/90 p-2 text-[11px] text-slate-700 dark:border-indigo-800/70 dark:bg-slate-900/90 dark:text-slate-200"
    : "mt-1.5 rounded-lg border border-slate-600/60 bg-slate-900/80 p-2 text-[11px] text-slate-200";

  if (!explanation) {
    return (
      <div className={boxCls}>
        Decision details unavailable for this message.
      </div>
    );
  }

  const rows: Array<{ label: string; value: string }> = [];
  if (explanation.intent_detected) {
    rows.push({ label: "Detected intent", value: explanation.intent_detected.replace(/_/g, " ") });
  }
  if (explanation.decision_source) {
    rows.push({
      label: "Decision source",
      value: SOURCE_HUMAN_LABELS[explanation.decision_source] || explanation.decision_source,
    });
  }
  if (explanation.language) {
    rows.push({ label: "Language", value: formatLanguageLabel(explanation.language) });
  }
  if (explanation.proposed_action) {
    rows.push({ label: "Proposed action", value: explanation.proposed_action.replace(/_/g, " ") });
  }
  if (explanation.confirmation_status) {
    rows.push({ label: "Customer confirmation", value: explanation.confirmation_status.replace(/_/g, " ") });
  }
  if (explanation.validated_date || explanation.validated_slot) {
    rows.push({
      label: "Validated schedule",
      value: [explanation.validated_date, explanation.validated_slot].filter(Boolean).join(" · "),
    });
  }
  if (explanation.proposal_version !== undefined && explanation.proposal_version !== null && explanation.proposal_version > 0) {
    rows.push({ label: "Proposal version", value: `v${explanation.proposal_version}` });
  }
  if (explanation.missing_information && explanation.missing_information.length > 0) {
    rows.push({ label: "Missing fields", value: explanation.missing_information.join(", ") });
  }
  if (explanation.safety_validation) {
    rows.push({ label: "Safety validation", value: explanation.safety_validation.replace(/_/g, " ") });
  }
  if (explanation.pincode_validation && explanation.pincode_validation !== "not_applicable") {
    rows.push({ label: "Pincode validation", value: explanation.pincode_validation.replace(/_/g, " ") });
  }
  if (explanation.serviceability_result && explanation.serviceability_result !== "not_applicable") {
    rows.push({ label: "Serviceability", value: explanation.serviceability_result.replace(/_/g, " ") });
  }
  if (explanation.brand_policy_restriction) {
    rows.push({ label: "Brand policy check", value: explanation.brand_policy_restriction.replace(/_/g, " ") });
  }
  if (explanation.human_takeover_active !== undefined) {
    rows.push({ label: "Human takeover", value: explanation.human_takeover_active ? "Active" : "Not active" });
  }
  if (explanation.tms_sync_result) {
    rows.push({ label: "TMS result", value: explanation.tms_sync_result.replace(/_/g, " ") });
  }
  if (explanation.duplicate_protection) {
    rows.push({ label: "Duplicate protection", value: explanation.duplicate_protection.replace(/_/g, " ") });
  }
  if (explanation.estimated_cost_inr !== undefined && explanation.estimated_cost_inr !== null) {
    rows.push({ label: "AI call cost", value: `₹${explanation.estimated_cost_inr}` });
  }

  if (rows.length === 0) {
    return <div className={boxCls}>Decision details unavailable for this message.</div>;
  }

  return (
    <dl className={boxCls}>
      <div className="grid grid-cols-1 gap-x-3 gap-y-1 sm:grid-cols-2">
        {rows.map((r) => (
          <div key={r.label} className="min-w-0">
            <dt className="inline text-[10px] opacity-75">{r.label}: </dt>
            <dd className="inline font-semibold capitalize">{r.value}</dd>
          </div>
        ))}
      </div>
    </dl>
  );
};
