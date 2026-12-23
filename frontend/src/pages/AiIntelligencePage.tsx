import React from "react";
import {
  ArrowRight,
  BookOpenCheck,
  CheckCircle2,
  Cpu,
  Lock,
  ShieldCheck,
  Sparkles,
} from "lucide-react";
import type {
  EvalSummaryResponse,
  OpsMetrics,
  PatternListResponse,
  RuntimeStatusResponse,
} from "../types";
import { Badge } from "../components/ui/Badge";

interface AiIntelligencePageProps {
  runtimeStatus: RuntimeStatusResponse | null;
  metrics: OpsMetrics | null;
  patterns: PatternListResponse;
  evalSummary: EvalSummaryResponse | null;
}

export const AiIntelligencePage: React.FC<AiIntelligencePageProps> = ({
  runtimeStatus,
  metrics,
  patterns,
  evalSummary,
}) => {
  const totalLiveReplies = metrics
    ? Object.values(metrics.gate_breakdown).reduce((acc, v) => acc + v, 0)
    : 0;
  const evalGateSplit = evalSummary?.eval_report?.gate_resolution_breakdown_pct || null;

  return (
    <div className="space-y-5">
      {/* Architecture Flow Visualization */}
      <section className="rounded-xl border border-slate-200 bg-white p-5 shadow-sm dark:border-slate-800 dark:bg-slate-900">
        <div className="flex flex-wrap items-center justify-between gap-2">
          <div>
            <h2 className="text-sm font-semibold text-slate-900 dark:text-white">
              Three-Gate Adaptive Intelligence Pipeline
            </h2>
            <p className="mt-0.5 text-xs text-slate-500 dark:text-slate-400">
              Deterministic rules and human-approved patterns run before privacy-guarded external
              AI fallback.
            </p>
          </div>
          <Badge tone="indigo">No Auto-Training · Explicit Consent Required</Badge>
        </div>

        <div className="mt-5 grid grid-cols-1 gap-3 md:grid-cols-4">
          <div className="rounded-xl border border-slate-200 bg-slate-50 p-3.5 dark:border-slate-800 dark:bg-slate-800/50">
            <div className="flex items-center justify-between">
              <span className="text-[11px] font-semibold uppercase tracking-wider text-slate-500">
                Safety & Context
              </span>
              <ShieldCheck className="h-4 w-4 text-emerald-600 dark:text-emerald-400" />
            </div>
            <div className="mt-2 text-xs font-semibold text-slate-900 dark:text-white">
              STOP, Abuse & State Lock
            </div>
            <p className="mt-1 text-[11px] leading-4 text-slate-500 dark:text-slate-400">
              Immediate local opt-out persistence, human takeover guard, and row-level locking.
            </p>
          </div>

          <div className="rounded-xl border border-emerald-200 bg-emerald-50/50 p-3.5 dark:border-emerald-900/50 dark:bg-emerald-950/20">
            <div className="flex items-center justify-between">
              <span className="text-[11px] font-semibold uppercase tracking-wider text-emerald-700 dark:text-emerald-400">
                Gate 1
              </span>
              <CheckCircle2 className="h-4 w-4 text-emerald-600 dark:text-emerald-400" />
            </div>
            <div className="mt-2 text-xs font-semibold text-slate-900 dark:text-white">
              Deterministic Python Rules
            </div>
            <p className="mt-1 text-[11px] leading-4 text-slate-600 dark:text-slate-300">
              IST calendar bounds, Sunday exclusion, 6-digit pincode checks, and contextual
              confirmations.
            </p>
          </div>

          <div className="rounded-xl border border-indigo-200 bg-indigo-50/50 p-3.5 dark:border-indigo-900/50 dark:bg-indigo-950/20">
            <div className="flex items-center justify-between">
              <span className="text-[11px] font-semibold uppercase tracking-wider text-indigo-700 dark:text-indigo-400">
                Gate 2
              </span>
              <BookOpenCheck className="h-4 w-4 text-indigo-600 dark:text-indigo-400" />
            </div>
            <div className="mt-2 text-xs font-semibold text-slate-900 dark:text-white">
              Human-Approved Patterns
            </div>
            <p className="mt-1 text-[11px] leading-4 text-slate-600 dark:text-slate-300">
              Matches generalized, PII-free cue rules explicitly approved by operators in the
              Knowledge Base.
            </p>
          </div>

          <div className="rounded-xl border border-amber-200 bg-amber-50/50 p-3.5 dark:border-amber-900/50 dark:bg-amber-950/20">
            <div className="flex items-center justify-between">
              <span className="text-[11px] font-semibold uppercase tracking-wider text-amber-700 dark:text-amber-400">
                Gate 3
              </span>
              <Sparkles className="h-4 w-4 text-amber-600 dark:text-amber-400" />
            </div>
            <div className="mt-2 text-xs font-semibold text-slate-900 dark:text-white">
              Privacy-Safe Gemini Fallback
            </div>
            <p className="mt-1 text-[11px] leading-4 text-slate-600 dark:text-slate-300">
              Sends only 6 allowlisted cue tags when rules miss. Never executes TMS writes
              directly.
            </p>
          </div>
        </div>
      </section>

      {/* Live Runtime Telemetry & Privacy Safeguards */}
      <div className="grid grid-cols-1 gap-4 lg:grid-cols-12">
        <div className="rounded-xl border border-slate-200 bg-white p-5 shadow-sm dark:border-slate-800 dark:bg-slate-900 lg:col-span-7">
          <h3 className="flex items-center gap-2 text-xs font-semibold uppercase tracking-wider text-slate-500 dark:text-slate-400">
            <Cpu className="h-4 w-4 text-indigo-600 dark:text-indigo-400" />
            <span>Live AI Configuration & DB Telemetry</span>
          </h3>

          <div className="mt-4 grid grid-cols-2 gap-3 sm:grid-cols-3">
            <div className="rounded-lg border border-slate-200 bg-slate-50 p-3 dark:border-slate-800 dark:bg-slate-800/50">
              <div className="text-[11px] text-slate-500 dark:text-slate-400">Configured Model</div>
              <div className="mt-1 truncate font-mono text-xs font-semibold text-slate-900 dark:text-white">
                {runtimeStatus?.gemini_model || "Unavailable"}
              </div>
              <div className="mt-0.5 text-[10px] text-slate-400">
                {runtimeStatus?.gemini_configured ? "API Key Configured" : "Key Unconfigured"}
              </div>
            </div>

            <div className="rounded-lg border border-slate-200 bg-slate-50 p-3 dark:border-slate-800 dark:bg-slate-800/50">
              <div className="text-[11px] text-slate-500 dark:text-slate-400">
                Gemini Invocations
              </div>
              <div className="mt-1 text-lg font-semibold text-slate-900 dark:text-white">
                {metrics?.total_llm_calls ?? "N/A"}
              </div>
              <div className="mt-0.5 text-[10px] text-slate-400">
                Est. spend: ₹{metrics?.total_estimated_cost_inr ?? 0}
              </div>
            </div>

            <div className="rounded-lg border border-slate-200 bg-slate-50 p-3 dark:border-slate-800 dark:bg-slate-800/50">
              <div className="text-[11px] text-slate-500 dark:text-slate-400">Pattern Knowledge</div>
              <div className="mt-1 text-lg font-semibold text-slate-900 dark:text-white">
                {patterns.approved.length} active
              </div>
              <div className="mt-0.5 text-[10px] text-slate-400">
                {patterns.candidates.filter((c) => c.status === "pending_approval").length} pending
                review
              </div>
            </div>
          </div>

          <div className="mt-4 border-t border-slate-100 pt-4 dark:border-slate-800">
            <div className="flex items-center justify-between text-xs">
              <span className="font-semibold text-slate-800 dark:text-slate-200">
                Live Decision Source Distribution (Database)
              </span>
              <span className="text-[11px] text-slate-400">{totalLiveReplies} total replies</span>
            </div>
            {totalLiveReplies === 0 || !metrics ? (
              <p className="mt-2 text-xs text-slate-500 dark:text-slate-400">
                No live agent/operator turns recorded yet in the active database.
              </p>
            ) : (
              <div className="mt-2.5 flex flex-wrap gap-2">
                {Object.entries(metrics.gate_breakdown).map(([k, count]) => {
                  const pct = Math.round((count / totalLiveReplies) * 100);
                  return (
                    <span
                      key={k}
                      className="rounded-lg border border-slate-200 bg-slate-50 px-2.5 py-1 text-xs font-medium text-slate-700 dark:border-slate-700 dark:bg-slate-800 dark:text-slate-200"
                    >
                      {k.replace(/_/g, " ")}: {count} ({pct}%)
                    </span>
                  );
                })}
              </div>
            )}
          </div>

          {evalGateSplit && (
            <div className="mt-4 rounded-lg border border-slate-200 bg-slate-50 p-3 text-xs dark:border-slate-800 dark:bg-slate-800/40">
              <div className="flex items-center justify-between font-medium text-slate-700 dark:text-slate-200">
                <span>Offline Evaluation Gate Split (Pilot Pack v1.1)</span>
                <Badge tone="neutral">Offline Only</Badge>
              </div>
              <div className="mt-1.5 flex flex-wrap gap-2 text-[11px] text-slate-600 dark:text-slate-300">
                {Object.entries(evalGateSplit).map(([gate, pct]) => (
                  <span key={gate}>
                    {gate}: <strong>{pct}%</strong>
                  </span>
                ))}
              </div>
            </div>
          )}
        </div>

        <div className="rounded-xl border border-slate-200 bg-white p-5 shadow-sm dark:border-slate-800 dark:bg-slate-900 lg:col-span-5">
          <h3 className="flex items-center gap-2 text-xs font-semibold uppercase tracking-wider text-slate-500 dark:text-slate-400">
            <Lock className="h-4 w-4 text-emerald-600 dark:text-emerald-400" />
            <span>Privacy & Clarification Safeguards</span>
          </h3>
          <ul className="mt-3 space-y-2.5 text-xs leading-5 text-slate-600 dark:text-slate-300">
            <li className="flex items-start gap-2">
              <ArrowRight className="mt-1 h-3.5 w-3.5 shrink-0 text-emerald-600" />
              <span>
                <strong>Strict Allowlist Payloads:</strong> Raw customer text, names, phone numbers,
                street addresses, and AWBs never leave the server to Gemini.
              </span>
            </li>
            <li className="flex items-start gap-2">
              <ArrowRight className="mt-1 h-3.5 w-3.5 shrink-0 text-emerald-600" />
              <span>
                <strong>Safe Clarification Fallback:</strong> Messages lacking safe cue signals
                trigger a localized clarification prompt without calling external AI.
              </span>
            </li>
            <li className="flex items-start gap-2">
              <ArrowRight className="mt-1 h-3.5 w-3.5 shrink-0 text-emerald-600" />
              <span>
                <strong>Python Consent Gate:</strong> External AI outputs require Pydantic validation
                and explicit customer confirmation before any TMS write-back.
              </span>
            </li>
          </ul>
        </div>
      </div>
    </div>
  );
};
