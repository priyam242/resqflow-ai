import React, { useState } from "react";
import { BookOpenCheck, Check, Plus, Power, ShieldCheck, X } from "lucide-react";
import type { PatternListResponse } from "../types";
import {
  formatCueLabel,
  formatIstTimestamp,
  formatLanguageLabel,
  getStatusMeta,
} from "../utils/labels";
import { Badge } from "../components/ui/Badge";
import { ConfirmModal } from "../components/ui/ConfirmModal";

interface KnowledgeBasePageProps {
  patterns: PatternListResponse;
  busy: boolean;
  defaultCueTags: string[];
  onApproveCandidate: (id: number) => Promise<void>;
  onRejectCandidate: (id: number) => Promise<void>;
  onCreatePattern: (payload: {
    cue_tags: string[];
    language: string;
    intent: "reattempt" | "prepaid" | "rto";
    day_offset?: number;
    slot?: "morning" | "afternoon" | "evening";
    rto_reason?: string;
  }) => Promise<void>;
  onTogglePatternActive?: (id: number, nextActive: boolean) => Promise<void>;
}

const RTO_REASON_OPTIONS = [
  { value: "customer_requested_return", label: "Customer Requested Return" },
  { value: "refused_delivery", label: "Refused Delivery" },
  { value: "not_ordered", label: "Not Ordered" },
  { value: "price_or_payment_issue", label: "Price or Payment Issue" },
  { value: "other", label: "Other" },
] as const;

function renderPatternSlotDetails(
  intent: string,
  slots: Record<string, unknown> | null | undefined
): string[] {
  if (!slots) return [];
  const parts: string[] = [];
  if (intent === "reattempt") {
    if (typeof slots.day_offset === "number") {
      parts.push(`Relative Day: +${slots.day_offset}d`);
    }
    if (typeof slots.slot === "string" && slots.slot.trim() !== "") {
      parts.push(`Slot: ${slots.slot}`);
    }
  }
  if (intent === "rto" && typeof slots.rto_reason === "string" && slots.rto_reason.trim() !== "") {
    parts.push(`RTO Reason: ${slots.rto_reason.replace(/_/g, " ")}`);
  }
  return parts;
}

export const KnowledgeBasePage: React.FC<KnowledgeBasePageProps> = ({
  patterns,
  busy,
  defaultCueTags,
  onApproveCandidate,
  onRejectCandidate,
  onCreatePattern,
  onTogglePatternActive,
}) => {
  const cueChoices = patterns.available_cue_tags || defaultCueTags;
  const [primaryCue, setPrimaryCue] = useState("ask_dispatch");
  const [secondaryCue, setSecondaryCue] = useState("time_after_sunset");
  const [language, setLanguage] = useState("en");
  const [intent, setIntent] = useState<"reattempt" | "prepaid" | "rto">("reattempt");
  const [dayOffset, setDayOffset] = useState<number>(1);
  const [slot, setSlot] = useState<"morning" | "afternoon" | "evening">("evening");
  const [rtoReason, setRtoReason] = useState("customer_requested_return");

  const [pendingDecision, setPendingDecision] = useState<{
    id: number;
    action: "approve" | "reject";
    pattern: string;
  } | null>(null);

  const pendingQueue = patterns.candidates.filter((c) => c.status === "pending_approval");
  const rejectedQueue = patterns.candidates.filter((c) => c.status === "rejected");
  const activeApprovedCount = patterns.approved.filter((p) => p.is_active).length;

  const handleSubmit = async (e: React.FormEvent) => {
    e.preventDefault();
    const cue_tags = Array.from(new Set([primaryCue, secondaryCue].filter(Boolean)));
    if (cue_tags.length === 0) return;
    await onCreatePattern({
      cue_tags,
      language,
      intent,
      ...(intent === "reattempt" ? { day_offset: dayOffset, slot } : {}),
      ...(intent === "rto" ? { rto_reason: rtoReason } : {}),
    });
  };

  const confirmModalSubmit = async () => {
    if (!pendingDecision) return;
    const { id, action } = pendingDecision;
    setPendingDecision(null);
    if (action === "approve") {
      await onApproveCandidate(id);
    } else {
      await onRejectCandidate(id);
    }
  };

  const parseCueSignature = (raw: string): string[] => {
    return raw
      .split(/\s+/)
      .filter((tok) => tok && tok !== "cues" && !["en", "hi", "hinglish", "ta"].includes(tok));
  };

  return (
    <div className="space-y-5">
      <div className="flex flex-wrap items-center justify-between gap-2 rounded-xl border border-slate-200 bg-white px-4 py-3 text-xs shadow-sm dark:border-slate-800 dark:bg-slate-900">
        <div className="flex items-center gap-2 text-slate-600 dark:text-slate-300">
          <ShieldCheck className="h-4 w-4 shrink-0 text-emerald-600 dark:text-emerald-400" />
          <span>
            Human approval is mandatory before any pattern enters Gate 2 runtime matching. Customer
            PII is never stored.
          </span>
        </div>
        <div className="flex items-center gap-2">
          <Badge tone="amber">{pendingQueue.length} Pending Review</Badge>
          <Badge tone="emerald">
            {activeApprovedCount} Active ({patterns.approved.length} Total)
          </Badge>
        </div>
      </div>

      {/* Pending Review + Approved Patterns */}
      <div className="grid grid-cols-1 gap-4 lg:grid-cols-2">
        <section className="rounded-xl border border-slate-200 bg-white p-5 shadow-sm dark:border-slate-800 dark:bg-slate-900">
          <h2 className="text-sm font-semibold text-slate-900 dark:text-white">
            Pending Candidate Approvals ({pendingQueue.length})
          </h2>
          <p className="mt-0.5 text-xs text-slate-500 dark:text-slate-400">
            Generalized cue combinations captured from unmatched turns awaiting operator sign-off.
          </p>

          <div className="mt-4 space-y-3">
            {pendingQueue.length === 0 ? (
              <div className="rounded-lg border border-dashed border-slate-200 p-6 text-center text-xs text-slate-500 dark:border-slate-700 dark:text-slate-400">
                No pattern candidates awaiting approval.
              </div>
            ) : (
              pendingQueue.map((cand) => {
                const cues = parseCueSignature(cand.proposed_pattern);
                const slotParts = renderPatternSlotDetails(cand.proposed_intent, cand.slots);
                return (
                  <div
                    key={cand.id}
                    className="rounded-xl border border-slate-200 bg-slate-50 p-3.5 dark:border-slate-800 dark:bg-slate-800/50"
                  >
                    <div className="flex flex-wrap items-center justify-between gap-2">
                      <div className="flex flex-wrap items-center gap-1.5">
                        <Badge tone="indigo">{formatLanguageLabel(cand.language)}</Badge>
                        <Badge tone="emerald">{cand.proposed_intent.replace(/_/g, " ")}</Badge>
                        {cand.duplicate_of_id ? (
                          <Badge tone="slate">Duplicate of #{cand.duplicate_of_id}</Badge>
                        ) : null}
                      </div>
                      <div className="flex items-center gap-1.5">
                        {cand.created_at ? (
                          <span className="text-[10px] text-slate-400">
                            {formatIstTimestamp(cand.created_at)}
                          </span>
                        ) : null}
                        <Badge tone="amber">Pending Approval</Badge>
                      </div>
                    </div>

                    <div className="mt-2.5 flex flex-wrap gap-1.5">
                      {cues.map((tag) => (
                        <span
                          key={tag}
                          title={`Cue ID: ${tag}`}
                          className="rounded-md border border-slate-200 bg-white px-2 py-0.5 text-[11px] font-medium text-slate-700 dark:border-slate-700 dark:bg-slate-900 dark:text-slate-200"
                        >
                          {formatCueLabel(tag)}{" "}
                          <span className="font-mono text-[10px] text-slate-400">({tag})</span>
                        </span>
                      ))}
                    </div>

                    <div className="mt-2 text-[11px] text-slate-600 dark:text-slate-300">
                      {slotParts.length > 0 ? (
                        <span>{slotParts.join(" · ")}</span>
                      ) : (
                        <span className="text-slate-400">Schedule slots: Not applicable</span>
                      )}
                    </div>

                    <div className="mt-3 flex items-center justify-end gap-2">
                      <button
                        type="button"
                        disabled={busy}
                        onClick={() =>
                          setPendingDecision({
                            id: cand.id,
                            action: "reject",
                            pattern: cand.proposed_pattern,
                          })
                        }
                        className="inline-flex items-center gap-1 rounded-lg border border-red-200 bg-white px-2.5 py-1 text-xs font-medium text-red-700 hover:bg-red-50 dark:border-red-900/60 dark:bg-slate-900 dark:text-red-300"
                      >
                        <X className="h-3.5 w-3.5" />
                        Reject
                      </button>
                      <button
                        type="button"
                        disabled={busy}
                        onClick={() =>
                          setPendingDecision({
                            id: cand.id,
                            action: "approve",
                            pattern: cand.proposed_pattern,
                          })
                        }
                        className="inline-flex items-center gap-1 rounded-lg bg-emerald-600 px-2.5 py-1 text-xs font-semibold text-white hover:bg-emerald-700"
                      >
                        <Check className="h-3.5 w-3.5" />
                        Approve
                      </button>
                    </div>
                  </div>
                );
              })
            )}
          </div>

          {rejectedQueue.length > 0 && (
            <div className="mt-5 border-t border-slate-100 pt-3 dark:border-slate-800">
              <div className="text-[11px] font-semibold text-slate-500 dark:text-slate-400">
                Rejected Candidates ({rejectedQueue.length})
              </div>
              <div className="mt-2 space-y-1.5">
                {rejectedQueue.slice(0, 5).map((r) => (
                  <div
                    key={r.id}
                    className="flex items-center justify-between rounded-lg border border-slate-200 px-3 py-1.5 text-[11px] text-slate-500 dark:border-slate-800 dark:text-slate-400"
                  >
                    <span className="truncate font-mono">{r.proposed_pattern}</span>
                    <Badge tone="red">Rejected</Badge>
                  </div>
                ))}
              </div>
            </div>
          )}
        </section>

        {/* Approved Patterns + Structured Manual Rule Builder */}
        <div className="space-y-4">
          <section className="rounded-xl border border-slate-200 bg-white p-5 shadow-sm dark:border-slate-800 dark:bg-slate-900">
            <div className="flex items-center gap-2">
              <BookOpenCheck className="h-4 w-4 text-indigo-600 dark:text-indigo-400" />
              <h2 className="text-sm font-semibold text-slate-900 dark:text-white">
                Add Structured Cue Pattern
              </h2>
            </div>
            <p className="mt-0.5 text-xs text-slate-500 dark:text-slate-400">
              Define a generalized cue combination using standardized intent tags and relative
              dates.
            </p>

            <form onSubmit={handleSubmit} className="mt-4 grid grid-cols-1 gap-3 sm:grid-cols-2">
              <div className="min-w-0">
                <label className="block text-[11px] font-medium text-slate-600 dark:text-slate-300">
                  Primary Cue Signal
                </label>
                <select
                  value={primaryCue}
                  onChange={(e) => setPrimaryCue(e.target.value)}
                  className="mt-1 w-full min-w-0 truncate rounded-lg border border-slate-200 bg-slate-50 px-2.5 py-1.5 text-xs text-slate-800 focus:border-indigo-500 focus:outline-none dark:border-slate-700 dark:bg-slate-800 dark:text-slate-200"
                >
                  {cueChoices.map((c) => (
                    <option key={c} value={c}>
                      {formatCueLabel(c)} ({c})
                    </option>
                  ))}
                </select>
              </div>

              <div className="min-w-0">
                <label className="block text-[11px] font-medium text-slate-600 dark:text-slate-300">
                  Secondary Cue Signal (Optional)
                </label>
                <select
                  value={secondaryCue}
                  onChange={(e) => setSecondaryCue(e.target.value)}
                  className="mt-1 w-full min-w-0 truncate rounded-lg border border-slate-200 bg-slate-50 px-2.5 py-1.5 text-xs text-slate-800 focus:border-indigo-500 focus:outline-none dark:border-slate-700 dark:bg-slate-800 dark:text-slate-200"
                >
                  <option value="">None</option>
                  {cueChoices.map((c) => (
                    <option key={c} value={c}>
                      {formatCueLabel(c)} ({c})
                    </option>
                  ))}
                </select>
              </div>

              <div className="min-w-0">
                <label className="block text-[11px] font-medium text-slate-600 dark:text-slate-300">
                  Language
                </label>
                <select
                  value={language}
                  onChange={(e) => setLanguage(e.target.value)}
                  className="mt-1 w-full min-w-0 truncate rounded-lg border border-slate-200 bg-slate-50 px-2.5 py-1.5 text-xs text-slate-800 focus:border-indigo-500 focus:outline-none dark:border-slate-700 dark:bg-slate-800 dark:text-slate-200"
                >
                  <option value="en">English</option>
                  <option value="hi">Hindi</option>
                  <option value="hinglish">Hinglish</option>
                  <option value="ta">Tamil</option>
                </select>
              </div>

              <div className="min-w-0">
                <label className="block text-[11px] font-medium text-slate-600 dark:text-slate-300">
                  Target Intent
                </label>
                <select
                  value={intent}
                  onChange={(e) => setIntent(e.target.value as "reattempt" | "prepaid" | "rto")}
                  className="mt-1 w-full min-w-0 truncate rounded-lg border border-slate-200 bg-slate-50 px-2.5 py-1.5 text-xs text-slate-800 focus:border-indigo-500 focus:outline-none dark:border-slate-700 dark:bg-slate-800 dark:text-slate-200"
                >
                  <option value="reattempt">Reattempt Delivery</option>
                  <option value="prepaid">Switch to Prepaid</option>
                  <option value="rto">Confirm Return (RTO)</option>
                </select>
              </div>

              {intent === "reattempt" && (
                <>
                  <div>
                    <label className="block text-[11px] font-medium text-slate-600 dark:text-slate-300">
                      Relative Delivery Day
                    </label>
                    <select
                      value={dayOffset}
                      onChange={(e) => setDayOffset(Number(e.target.value))}
                      className="mt-1 w-full rounded-lg border border-slate-200 bg-slate-50 px-2.5 py-1.5 text-xs text-slate-800 dark:border-slate-700 dark:bg-slate-800 dark:text-slate-200"
                    >
                      <option value={0}>Same day (+0d)</option>
                      <option value={1}>Tomorrow (+1d)</option>
                      <option value={2}>Day after tomorrow (+2d)</option>
                      <option value={3}>In 3 days (+3d)</option>
                    </select>
                  </div>
                  <div>
                    <label className="block text-[11px] font-medium text-slate-600 dark:text-slate-300">
                      Delivery Slot
                    </label>
                    <select
                      value={slot}
                      onChange={(e) =>
                        setSlot(e.target.value as "morning" | "afternoon" | "evening")
                      }
                      className="mt-1 w-full rounded-lg border border-slate-200 bg-slate-50 px-2.5 py-1.5 text-xs text-slate-800 dark:border-slate-700 dark:bg-slate-800 dark:text-slate-200"
                    >
                      <option value="morning">Morning</option>
                      <option value="afternoon">Afternoon</option>
                      <option value="evening">Evening</option>
                    </select>
                  </div>
                </>
              )}

              {intent === "rto" && (
                <div className="sm:col-span-2">
                  <label className="block text-[11px] font-medium text-slate-600 dark:text-slate-300">
                    RTO Reason Code
                  </label>
                  <select
                    value={rtoReason}
                    onChange={(e) => setRtoReason(e.target.value)}
                    className="mt-1 w-full rounded-lg border border-slate-200 bg-slate-50 px-2.5 py-1.5 text-xs text-slate-800 dark:border-slate-700 dark:bg-slate-800 dark:text-slate-200"
                  >
                    {RTO_REASON_OPTIONS.map((opt) => (
                      <option key={opt.value} value={opt.value}>
                        {opt.label} ({opt.value})
                      </option>
                    ))}
                  </select>
                </div>
              )}

              <div className="sm:col-span-2">
                <button
                  type="submit"
                  disabled={busy}
                  className="inline-flex items-center gap-1.5 rounded-lg bg-[#0F172A] px-3.5 py-2 text-xs font-semibold text-white hover:bg-slate-800 disabled:opacity-50 dark:bg-indigo-600 dark:hover:bg-indigo-500"
                >
                  <Plus className="h-3.5 w-3.5" />
                  <span>Add Approved Pattern</span>
                </button>
              </div>
            </form>
          </section>

          <section className="rounded-xl border border-slate-200 bg-white p-5 shadow-sm dark:border-slate-800 dark:bg-slate-900">
            <h2 className="text-sm font-semibold text-slate-900 dark:text-white">
              Approved Knowledge Base ({activeApprovedCount} active / {patterns.approved.length} total)
            </h2>
            <div className="mt-3 space-y-2">
              {patterns.approved.length === 0 ? (
                <p className="text-xs text-slate-500 dark:text-slate-400">
                  No approved Gate 2 patterns yet.
                </p>
              ) : (
                patterns.approved.map((pat) => {
                  const statusMeta = getStatusMeta(pat.is_active ? "succeeded" : "rejected");
                  const cues = parseCueSignature(pat.pattern_text);
                  const slotParts = renderPatternSlotDetails(pat.intent, pat.slots);
                  return (
                    <div
                      key={pat.id}
                      className="rounded-lg border border-slate-200 bg-slate-50 p-3 text-xs dark:border-slate-800 dark:bg-slate-800/40"
                    >
                      <div className="flex flex-wrap items-center justify-between gap-2">
                        <div className="flex flex-wrap items-center gap-1.5">
                          <Badge tone="indigo">{formatLanguageLabel(pat.language)}</Badge>
                          <Badge tone="emerald">{pat.intent.replace(/_/g, " ")}</Badge>
                          <Badge tone={pat.is_active ? "emerald" : "slate"}>
                            {pat.is_active ? "Active" : "Inactive"}
                          </Badge>
                        </div>
                        <div className="flex flex-wrap items-center gap-2">
                          <span className="text-[11px] text-slate-500 dark:text-slate-400">
                            Used {pat.usage_count}x · {statusMeta.label}
                          </span>
                          {onTogglePatternActive && (
                            <button
                              type="button"
                              disabled={busy}
                              onClick={() => void onTogglePatternActive(pat.id, !pat.is_active)}
                              className="inline-flex items-center gap-1 rounded-md border border-slate-200 bg-white px-2 py-0.5 text-[11px] font-medium text-slate-700 hover:bg-slate-100 disabled:opacity-50 dark:border-slate-700 dark:bg-slate-900 dark:text-slate-200 dark:hover:bg-slate-800"
                            >
                              <Power className="h-3 w-3" />
                              <span>{pat.is_active ? "Deactivate" : "Reactivate"}</span>
                            </button>
                          )}
                        </div>
                      </div>
                      <div className="mt-2 flex flex-wrap gap-1.5">
                        {cues.map((c) => (
                          <span
                            key={c}
                            className="rounded border border-slate-200 bg-white px-2 py-0.5 text-[11px] text-slate-700 dark:border-slate-700 dark:bg-slate-900 dark:text-slate-200"
                          >
                            {formatCueLabel(c)}
                          </span>
                        ))}
                      </div>
                      {slotParts.length > 0 && (
                        <div className="mt-1.5 text-[11px] text-slate-500 dark:text-slate-400">
                          {slotParts.join(" · ")}
                        </div>
                      )}
                    </div>
                  );
                })
              )}
            </div>
          </section>
        </div>
      </div>

      <ConfirmModal
        open={Boolean(pendingDecision)}
        title={
          pendingDecision?.action === "approve"
            ? "Approve Learned Pattern?"
            : "Reject Pattern Candidate?"
        }
        description={
          pendingDecision?.action === "approve"
            ? `Approving "${pendingDecision.pattern}" activates it inside Gate 2 runtime matching before external AI fallback.`
            : `Rejecting "${pendingDecision?.pattern}" keeps it inactive so it will never match live customer messages.`
        }
        confirmLabel={
          pendingDecision?.action === "approve" ? "Approve Pattern" : "Reject Candidate"
        }
        tone={pendingDecision?.action === "reject" ? "danger" : "primary"}
        busy={busy}
        onConfirm={() => void confirmModalSubmit()}
        onCancel={() => setPendingDecision(null)}
      />
    </div>
  );
};
