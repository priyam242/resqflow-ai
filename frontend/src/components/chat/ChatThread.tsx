import React, { useEffect, useRef } from "react";
import {
  AlertCircle,
  Bot,
  CalendarClock,
  Check,
  MessageSquare,
  PanelRight,
  PhoneCall,
  Send,
  ShieldAlert,
  User,
  UserCog,
} from "lucide-react";
import type { ConversationDetail, VoiceCallResult } from "../../types";
import {
  SOURCE_BADGE,
  formatIstTimestamp,
  formatLanguageLabel,
  getStatusMeta,
} from "../../utils/labels";
import { Badge } from "../ui/Badge";

interface ChatThreadProps {
  detail: ConversationDetail | null;
  busy: boolean;
  customerInput: string;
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
  onCustomerInputChange: (v: string) => void;
  onSendSimulatedCustomerReply: () => void;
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
  customerInput,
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
  onCustomerInputChange,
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
  const bottomRef = useRef<HTMLDivElement | null>(null);

  useEffect(() => {
    bottomRef.current?.scrollIntoView({ behavior: "smooth", block: "end" });
  }, [detail?.conversation.id, detail?.messages.length]);

  if (!detail) {
    return (
      <section className="flex h-full min-h-[420px] flex-col items-center justify-center rounded-xl border border-slate-200 bg-white p-8 text-center shadow-sm dark:border-slate-800 dark:bg-slate-900">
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
  const isHumanMode = conv.assigned_mode === "human";

  const handleComposerKeyDown = (
    e: React.KeyboardEvent<HTMLTextAreaElement>,
    submitFn: () => void
  ) => {
    if (e.key === "Enter" && !e.shiftKey) {
      e.preventDefault();
      if (!busy) submitFn();
    }
  };

  return (
    <section
      aria-label="Customer conversation workspace"
      className="flex h-full min-h-[460px] flex-col overflow-hidden rounded-xl border border-slate-200 bg-white shadow-sm dark:border-slate-800 dark:bg-slate-900"
    >
      {/* Header Bar */}
      <div className="shrink-0 border-b border-slate-200 px-3.5 py-2.5 dark:border-slate-800">
        <div className="flex flex-wrap items-center justify-between gap-2">
          <div className="min-w-0">
            <div className="flex flex-wrap items-center gap-2">
              <span className="truncate font-mono text-sm font-semibold text-slate-900 dark:text-white">
                {conv.awb}
              </span>
              <Badge tone="neutral">{formatLanguageLabel(conv.language)}</Badge>
              <Badge tone={isHumanMode ? "indigo" : "emerald"}>
                {isHumanMode ? "Human Mode" : "AI Mode"}
              </Badge>
              <Badge tone={stateMeta.tone}>{stateMeta.label}</Badge>
            </div>
            <div className="mt-0.5 text-[11px] text-slate-500 dark:text-slate-400">
              {ship.brand || "Brand"} · {ship.reason_code || "NDR"}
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
          </div>
        </div>

        {/* Simulated IVR Voice Call Drawer */}
        {voicePreview && (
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

        {/* Structured Pending Confirmation Proposal Card */}
        {conv.state === "awaiting_confirmation" && conv.pending_action && (
          <div className="mt-2.5 flex flex-wrap items-center justify-between gap-2 rounded-lg border border-amber-200 bg-amber-50/75 px-3 py-2 dark:border-amber-900/50 dark:bg-amber-950/25">
            <div className="flex items-center gap-2 text-xs">
              <CalendarClock className="h-4 w-4 shrink-0 text-amber-700 dark:text-amber-400" />
              <div>
                <span className="font-semibold text-amber-950 dark:text-amber-200">
                  Pending {conv.pending_action.replace(/_/g, " ")} confirmation
                </span>
                <span className="ml-2 text-[11px] text-amber-800 dark:text-amber-300">
                  Waiting for explicit customer consent before TMS sync
                </span>
              </div>
            </div>
            <Badge tone="amber">Consent Required</Badge>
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
      <div className="rq-scroll flex-1 space-y-3 overflow-y-auto bg-[#F8FAFC] p-3.5 dark:bg-[#0B1120]/70">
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
                    {sourceMeta && (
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
              </div>
            </div>
          );
        })}
        <div ref={bottomRef} />
      </div>

      {/* Sticky Composer Footer */}
      <div className="shrink-0 space-y-2.5 border-t border-slate-200 bg-white p-3 dark:border-slate-800 dark:bg-slate-900">
        {isHumanMode && (
          <div className="space-y-2 rounded-lg border border-indigo-200 bg-indigo-50/50 p-2.5 dark:border-indigo-900/50 dark:bg-indigo-950/20">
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
                  value={opsReattemptDate}
                  onChange={(e) => {
                    onOpsReattemptDateChange(e.target.value);
                    onCancelOpsConfirm();
                  }}
                  aria-label="Reattempt date (IST)"
                  className="rounded-lg border border-indigo-200 bg-white px-2.5 py-1.5 text-xs dark:border-indigo-800 dark:bg-slate-800"
                />
                <select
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
        )}

        {/* Simulated Customer Input Composer */}
        <div className="flex items-end gap-2">
          <div className="flex-1">
            <label htmlFor="customer-sim-input" className="sr-only">
              Simulated customer reply
            </label>
            <textarea
              id="customer-sim-input"
              rows={1}
              value={customerInput}
              onChange={(e) => onCustomerInputChange(e.target.value)}
              onKeyDown={(e) => handleComposerKeyDown(e, onSendSimulatedCustomerReply)}
              placeholder="Simulate customer reply..."
              className="min-h-[38px] w-full resize-none rounded-lg border border-slate-200 bg-slate-50 px-3 py-2 text-xs text-slate-900 placeholder:text-slate-400 focus:border-emerald-500 focus:bg-white focus:outline-none dark:border-slate-700 dark:bg-slate-800 dark:text-white"
            />
          </div>
          <button
            type="button"
            disabled={busy || !customerInput.trim()}
            onClick={onSendSimulatedCustomerReply}
            className="inline-flex h-[38px] shrink-0 items-center gap-1.5 rounded-lg bg-emerald-600 px-3.5 text-xs font-semibold text-white transition hover:bg-emerald-700 disabled:opacity-50"
          >
            <Send className="h-3.5 w-3.5" />
            <span>{busy ? "Sending..." : "Simulate Reply"}</span>
          </button>
        </div>
      </div>
    </section>
  );
};
