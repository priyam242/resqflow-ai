import React from "react";
import { AlertCircle, BarChart3, CheckCircle2, Info, ShieldCheck } from "lucide-react";
import type { EvalSummaryResponse } from "../types";
import { formatLanguageLabel } from "../utils/labels";
import { Badge } from "../components/ui/Badge";

interface EvaluationLabPageProps {
  evalSummary: EvalSummaryResponse | null;
  evalError: string | null;
}

export const EvaluationLabPage: React.FC<EvaluationLabPageProps> = ({
  evalSummary,
  evalError,
}) => {
  const report = evalSummary?.eval_report || null;
  const profile = evalSummary?.dataset_profile as
    | {
        ndr_events?: { total_records?: number };
        sample_conversations?: { total_conversations?: number };
      }
    | null;

  return (
    <div className="space-y-5">
      {/* Mandatory Offline Simulation Banner */}
      <div className="rounded-xl border border-indigo-200 bg-indigo-50/70 p-4 dark:border-indigo-900/50 dark:bg-indigo-950/25">
        <div className="flex flex-wrap items-start justify-between gap-3">
          <div className="flex items-start gap-2.5">
            <BarChart3 className="mt-0.5 h-4 w-4 shrink-0 text-indigo-700 dark:text-indigo-400" />
            <div className="text-xs leading-5 text-indigo-950 dark:text-indigo-200">
              <div className="font-semibold">
                Offline Simulated Evaluation (Mock TMS — Not Live Delivery)
              </div>
              <p className="mt-0.5 text-[11px] text-indigo-900/80 dark:text-indigo-300">
                Pilot Dataset v1.1 · 300 Supplied Conversations · Simulated TMS Harness. Measures
                intent/action classification accuracy and mock-booking invariants; does not represent
                live physical delivery completion.
              </p>
            </div>
          </div>
          <Badge tone="indigo">Simulated Benchmark</Badge>
        </div>
      </div>

      {evalError && (
        <div className="flex items-center gap-2 rounded-xl border border-red-200 bg-red-50 p-4 text-xs text-red-700 dark:border-red-900/60 dark:bg-red-950/30 dark:text-red-300">
          <AlertCircle className="h-4 w-4 shrink-0" />
          <span>{evalError}</span>
        </div>
      )}

      {!report ? (
        <div className="rounded-xl border border-slate-200 bg-white p-6 text-xs text-slate-600 shadow-sm dark:border-slate-800 dark:bg-slate-900 dark:text-slate-300">
          No <code className="font-mono">docs/eval_report.json</code> artifact loaded on this
          server. Run <code className="font-mono">evaluation/run_eval.py</code> locally to generate
          offline simulated aggregate metrics.
        </div>
      ) : (
        <>
          <div className="grid grid-cols-1 gap-3 sm:grid-cols-2 lg:grid-cols-4">
            <div className="rounded-xl border border-slate-200 bg-white p-4 shadow-sm dark:border-slate-800 dark:bg-slate-900">
              <div className="text-xs font-medium text-slate-500 dark:text-slate-400">
                Offline Intent Accuracy (Simulated)
              </div>
              <div className="mt-2 text-2xl font-semibold text-slate-900 dark:text-white">
                {report.overall_accuracy_pct}%
              </div>
              <p className="mt-1 text-[11px] text-slate-500 dark:text-slate-400">
                {report.passed_conversations} / {report.total_conversations} simulated passes
              </p>
            </div>

            <div className="rounded-xl border border-slate-200 bg-white p-4 shadow-sm dark:border-slate-800 dark:bg-slate-900">
              <div className="text-xs font-medium text-slate-500 dark:text-slate-400">
                Actioned Intents (Simulated)
              </div>
              <div className="mt-2 text-2xl font-semibold text-slate-900 dark:text-white">
                {report.actioned_shipments_count ?? 0}
              </div>
              <p className="mt-1 text-[11px] text-slate-500 dark:text-slate-400">
                Confirmed Rescued: N/A (Mock TMS) · R:{report.scheduled_reattempts_count ?? 0} · A:
                {report.address_updates_count ?? 0} · P:{report.prepaid_conversions_count ?? 0}
              </p>
            </div>

            <div className="rounded-xl border border-slate-200 bg-white p-4 shadow-sm dark:border-slate-800 dark:bg-slate-900">
              <div className="text-xs font-medium text-slate-500 dark:text-slate-400">
                Est. AI Cost / Actioned Intent
              </div>
              <div className="mt-2 text-2xl font-semibold text-slate-900 dark:text-white">
                ₹{report.cost_per_actioned_shipment_inr ?? report.total_estimated_cost_inr ?? 0}
              </div>
              <p className="mt-1 text-[11px] text-slate-500 dark:text-slate-400">
                {(report.total_estimated_cost_inr ?? 0) === 0
                  ? "0 Gemini fallback calls in offline rules eval (live Gate 3 costs tracked on Overview) · ₹10 target N/A"
                  : "Confirmed Cost / Rescue: N/A · ₹10 Benchmark Unverified"}
              </p>
            </div>

            <div className="rounded-xl border border-slate-200 bg-white p-4 shadow-sm dark:border-slate-800 dark:bg-slate-900">
              <div className="text-xs font-medium text-slate-500 dark:text-slate-400">
                Double-Bookings (Simulated)
              </div>
              <div className="mt-2 flex items-center gap-2 text-2xl font-semibold text-slate-900 dark:text-white">
                <span>{report.double_booking_count}</span>
                <CheckCircle2 className="h-5 w-5 text-emerald-600 dark:text-emerald-400" />
              </div>
              <p className="mt-1 text-[11px] text-slate-500 dark:text-slate-400">
                Includes deterministic dropped-response reconciliation tests
              </p>
            </div>
          </div>

          <div className="grid grid-cols-1 gap-4 lg:grid-cols-2">
            <section className="rounded-xl border border-slate-200 bg-white p-5 shadow-sm dark:border-slate-800 dark:bg-slate-900">
              <h3 className="text-xs font-semibold uppercase tracking-wider text-slate-500 dark:text-slate-400">
                Accuracy by Gold Action (Offline Pilot v1.1)
              </h3>
              <div className="mt-4 space-y-2.5">
                {Object.entries(report.per_action_accuracy_pct).map(([action, pct]) => (
                  <div key={action} className="space-y-1 text-xs">
                    <div className="flex justify-between">
                      <span className="font-mono text-slate-700 dark:text-slate-200">{action}</span>
                      <span className="font-semibold text-slate-900 dark:text-white">{pct}%</span>
                    </div>
                    <div className="h-2 w-full overflow-hidden rounded-full bg-slate-100 dark:bg-slate-800">
                      <div
                        className="h-full rounded-full bg-emerald-600"
                        style={{ width: `${pct}%` }}
                      />
                    </div>
                  </div>
                ))}
              </div>
            </section>

            <div className="space-y-4">
              <section className="rounded-xl border border-slate-200 bg-white p-5 shadow-sm dark:border-slate-800 dark:bg-slate-900">
                <h3 className="text-xs font-semibold uppercase tracking-wider text-slate-500 dark:text-slate-400">
                  Accuracy by Language & Rules Split
                </h3>
                <div className="mt-4 space-y-2.5">
                  {Object.entries(report.per_language_accuracy_pct).map(([lang, pct]) => (
                    <div key={lang} className="space-y-1 text-xs">
                      <div className="flex justify-between">
                        <span className="font-medium text-slate-700 dark:text-slate-200">
                          {formatLanguageLabel(lang)}
                        </span>
                        <span className="font-semibold text-slate-900 dark:text-white">{pct}%</span>
                      </div>
                      <div className="h-2 w-full overflow-hidden rounded-full bg-slate-100 dark:bg-slate-800">
                        <div
                          className="h-full rounded-full bg-[#0F172A] dark:bg-indigo-500"
                          style={{ width: `${pct}%` }}
                        />
                      </div>
                    </div>
                  ))}
                </div>

                <div className="mt-4 border-t border-slate-100 pt-3 dark:border-slate-800">
                  <div className="text-xs font-semibold text-slate-700 dark:text-slate-200">
                    Rules vs. Template Resolution Split
                  </div>
                  <div className="mt-2 flex flex-wrap gap-2">
                    {Object.entries(report.gate_resolution_breakdown_pct).map(([gate, pct]) => (
                      <span
                        key={gate}
                        className="rounded-lg border border-slate-200 bg-slate-50 px-3 py-1 text-xs font-medium text-slate-700 dark:border-slate-700 dark:bg-slate-800 dark:text-slate-200"
                      >
                        {gate}: {pct}%
                      </span>
                    ))}
                  </div>
                </div>
              </section>

              <section className="rounded-xl border border-slate-200 bg-white p-5 shadow-sm dark:border-slate-800 dark:bg-slate-900">
                <h3 className="flex items-center gap-1.5 text-xs font-semibold uppercase tracking-wider text-slate-500 dark:text-slate-400">
                  <Info className="h-3.5 w-3.5 text-indigo-600" />
                  <span>Evaluation Limitations & Dataset Scope</span>
                </h3>
                <ul className="mt-2.5 space-y-1.5 text-xs leading-5 text-slate-600 dark:text-slate-300">
                  <li className="flex items-start gap-2">
                    <ShieldCheck className="mt-1 h-3.5 w-3.5 shrink-0 text-emerald-600" />
                    <span>
                      Dataset profile: {profile?.ndr_events?.total_records ?? 2000} synthetic NDR
                      events, {profile?.sample_conversations?.total_conversations ?? 300}{" "}
                      conversations across 4 languages.
                    </span>
                  </li>
                  <li>
                    • {report.ai_cost_note || "Excludes messaging, compute, and ops desk labor."}
                  </li>
                  <li>
                    • Confirmed physical rescue metrics remain <code className="font-mono">null</code>{" "}
                    until connected to post-delivery carrier outcomes.
                  </li>
                </ul>
              </section>
            </div>
          </div>
        </>
      )}
    </div>
  );
};
