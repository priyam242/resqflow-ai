import React, { useMemo } from "react";
import {
  Activity,
  ArrowUpRight,
  CheckCircle2,
  Clock,
  IndianRupee,
  Info,
  Package,
  RotateCcw,
  TrendingUp,
  UserCog,
  Users,
} from "lucide-react";
import type { ConversationSummary, OpsMetrics } from "../types";
import {
  formatLanguageLabel,
  formatReasonLabel,
  formatRelativeTime,
  getStatusMeta,
} from "../utils/labels";
import { Badge } from "../components/ui/Badge";
import { KpiCard } from "../components/ui/KpiCard";
import { DashboardSkeleton } from "../components/ui/Skeleton";
import {
  ActivityTrendLineChart,
  DecisionSourceChart,
  HorizontalBarSvgChart,
  ShipmentStatusDonut,
  buildLanguageAndReasonSeries,
} from "../components/charts/AnalyticsCharts";

interface OverviewPageProps {
  metrics: OpsMetrics | null;
  allConversations: ConversationSummary[];
  actionedKpiTitle: string;
  onOpenShipment: (conversationId: string) => void;
  onNavigateEval: () => void;
}

function fallbackCounts(
  items: ConversationSummary[],
  keyFn: (c: ConversationSummary) => string
): Record<string, number> {
  const counts: Record<string, number> = {};
  for (const item of items) {
    const k = keyFn(item);
    counts[k] = (counts[k] || 0) + 1;
  }
  return counts;
}

export const OverviewPage: React.FC<OverviewPageProps> = ({
  metrics,
  allConversations,
  actionedKpiTitle,
  onOpenShipment,
  onNavigateEval,
}) => {
  const statusBreakdown = useMemo(
    () =>
      metrics?.status_breakdown ??
      fallbackCounts(allConversations, (c) => c.shipment_status || "open"),
    [metrics?.status_breakdown, allConversations]
  );

  const reasonBreakdown = useMemo(
    () =>
      metrics?.reason_breakdown ??
      fallbackCounts(allConversations, (c) => c.reason_code || "UNKNOWN"),
    [metrics?.reason_breakdown, allConversations]
  );

  const languageBreakdown = useMemo(
    () =>
      metrics?.language_breakdown ??
      fallbackCounts(allConversations, (c) => c.language || "en"),
    [metrics?.language_breakdown, allConversations]
  );

  const { reasonItems, langItems } = useMemo(
    () => buildLanguageAndReasonSeries(reasonBreakdown, languageBreakdown),
    [reasonBreakdown, languageBreakdown]
  );

  if (!metrics) {
    return <DashboardSkeleton />;
  }

  const milestones = metrics.recovery_milestones || {
    ndr_received: metrics.total_shipments,
    customer_contacted: metrics.contacted_count,
    customer_responded: metrics.customer_responded_count ?? 0,
    recovery_action_confirmed: metrics.actioned_count,
    tms_write_successful: metrics.tms_write_success_count ?? metrics.actioned_count,
    physical_delivery_confirmed: metrics.confirmed_deliveries_count,
  };

  const humanRate =
    metrics.human_intervention_rate_pct !== null &&
    metrics.human_intervention_rate_pct !== undefined
      ? `${metrics.human_intervention_rate_pct}%`
      : metrics.total_shipments > 0
      ? `${((metrics.human_escalated_count / metrics.total_shipments) * 100).toFixed(1)}%`
      : "N/A";

  const respondentActionRate =
    metrics.customer_responded_count && metrics.customer_responded_count > 0
      ? ((metrics.actioned_count / metrics.customer_responded_count) * 100).toFixed(1)
      : null;

  return (
    <div className="space-y-5">
      {/* Honest Data Scope Notice */}
      <div className="flex flex-wrap items-center justify-between gap-3 rounded-xl border border-slate-200 bg-white px-4 py-3 text-xs shadow-sm dark:border-slate-800 dark:bg-slate-900">
        <div className="flex items-start gap-2.5 text-slate-600 dark:text-slate-300">
          <Info className="mt-0.5 h-4 w-4 shrink-0 text-indigo-600 dark:text-indigo-400" />
          <div>
            <span className="font-semibold text-slate-900 dark:text-white">
              Live Database Metrics ({metrics.total_shipments} ingested shipments):
            </span>{" "}
            Scheduled actions reflect customer-confirmed TMS write-backs. Physical delivery
            verification is <strong className="text-slate-900 dark:text-white">N/A</strong>{" "}
            (downstream delivery feed not connected in sandbox).
          </div>
        </div>
        <button
          type="button"
          onClick={onNavigateEval}
          className="inline-flex items-center gap-1 font-medium text-indigo-600 hover:underline focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-indigo-500 dark:text-indigo-400"
        >
          <span>View Offline 300-Conv Eval</span>
          <ArrowUpRight className="h-3.5 w-3.5" />
        </button>
      </div>

      {/* 6 Core Operational KPIs */}
      <div className="grid grid-cols-1 gap-3 sm:grid-cols-2 lg:grid-cols-3 2xl:grid-cols-6">
        <KpiCard
          title="Total NDRs"
          value={metrics.total_shipments}
          subtitle="Live DB records"
          tooltip="Total failed COD shipments currently ingested in the live database."
          icon={Package}
          accentClass="text-slate-700 dark:text-slate-300"
        />
        <KpiCard
          title="Customers Contacted"
          value={metrics.contacted_count}
          unit={metrics.contact_rate_pct !== null ? `(${metrics.contact_rate_pct}%)` : undefined}
          subtitle={`${metrics.customer_responded_count ?? "N/A"} responded`}
          tooltip="Distinct failed shipments with at least one outreach conversation and customer reply count."
          icon={Users}
          accentClass="text-indigo-600 dark:text-indigo-400"
        />
        <KpiCard
          title={actionedKpiTitle}
          value={metrics.actioned_count}
          unit={metrics.actioned_pct !== null ? `(${metrics.actioned_pct}%)` : undefined}
          subtitle={`R:${metrics.scheduled_reattempts_count ?? 0} · A:${
            metrics.address_updates_count ?? 0
          } · P:${metrics.prepaid_conversions_count ?? 0}${
            respondentActionRate ? ` · ${respondentActionRate}% of replies` : ""
          }`}
          tooltip="Shipments where customer confirmed reattempt, address update, or prepaid conversion out of total ingested shipments (and share of responding customers). Not counted as physically delivered."
          icon={CheckCircle2}
          accentClass="text-emerald-600 dark:text-emerald-400"
        />
        <KpiCard
          title="Median Resolution"
          value={
            metrics.median_time_to_resolve_minutes !== null
              ? metrics.median_time_to_resolve_minutes
              : "N/A"
          }
          unit={metrics.median_time_to_resolve_minutes !== null ? "min" : undefined}
          subtitle="Resolved turns (excl. timeouts)"
          tooltip="Median minutes from initial outreach to resolved state across resolved conversations (includes rapid automated eval runs; excludes unresponded timeouts)."
          icon={Clock}
          accentClass="text-indigo-600 dark:text-indigo-400"
        />
        <KpiCard
          title="Confirmed RTO"
          value={metrics.rto_count}
          subtitle={`${metrics.opted_out_count} opted out (STOP)`}
          tooltip="Shipments explicitly confirmed by customers for return-to-origin."
          icon={RotateCcw}
          accentClass="text-red-600 dark:text-red-400"
        />
        <KpiCard
          title="Human Intervention"
          value={metrics.human_escalated_count}
          unit={humanRate !== "N/A" ? `(${humanRate})` : undefined}
          subtitle="Timeouts & ops takeovers"
          tooltip="Conversations assigned to Human Operations from no-reply timeouts, abuse/escalation rules, or manual takeover (even before an operator sends a message)."
          icon={UserCog}
          accentClass="text-amber-600 dark:text-amber-400"
        />
      </div>

      {/* Section 6: Business Impact, Cost Assumption & Recovery Milestones */}
      <div className="grid grid-cols-1 gap-4 lg:grid-cols-12">
        <section className="rounded-xl border border-slate-200 bg-white p-4 shadow-sm dark:border-slate-800 dark:bg-slate-900 lg:col-span-5">
          <div className="flex items-center justify-between border-b border-slate-100 pb-2.5 dark:border-slate-800">
            <h2 className="flex items-center gap-1.5 text-xs font-semibold uppercase tracking-wider text-slate-600 dark:text-slate-300">
              <IndianRupee className="h-3.5 w-3.5 text-indigo-600 dark:text-indigo-400" />
              <span>Business Impact &amp; Cost Assumption</span>
            </h2>
            <Badge tone="amber">Assumption Range</Badge>
          </div>

          <div className="mt-3 space-y-3 text-xs">
            <div className="rounded-lg border border-slate-200 bg-slate-50 p-3 dark:border-slate-800 dark:bg-slate-800/50">
              <div className="text-[11px] font-medium text-slate-500 dark:text-slate-400">
                Potential RTO Cost Exposure (Unresolved Eligible Cohort:{" "}
                {metrics.rto_exposure_eligible_count ?? "N/A"})
              </div>
              <div className="mt-1 text-lg font-semibold text-slate-900 dark:text-white">
                {metrics.rto_exposure_inr_low !== null &&
                metrics.rto_exposure_inr_low !== undefined &&
                metrics.rto_exposure_inr_high !== null &&
                metrics.rto_exposure_inr_high !== undefined
                  ? `₹${metrics.rto_exposure_inr_low.toLocaleString()} – ₹${metrics.rto_exposure_inr_high.toLocaleString()}`
                  : "N/A"}
              </div>
              <p className="mt-1 text-[11px] leading-4 text-slate-500 dark:text-slate-400">
                Hypothetical range at INR 150–200 per at-risk RTO shipment (challenge brief
                assumption). <strong>Not</strong> reported as realized savings or ROI.
              </p>
            </div>

            <div className="grid grid-cols-2 gap-2.5">
              <div className="rounded-lg border border-slate-200 bg-slate-50 p-2.5 dark:border-slate-800 dark:bg-slate-800/50">
                <div className="text-[11px] text-slate-500 dark:text-slate-400">
                  Est. AI Cost / Actioned
                </div>
                <div className="mt-0.5 font-mono text-sm font-semibold text-slate-900 dark:text-white">
                  {metrics.cost_per_actioned_shipment_inr !== null &&
                  metrics.cost_per_actioned_shipment_inr !== undefined
                    ? `₹${metrics.cost_per_actioned_shipment_inr}`
                    : "N/A"}
                </div>
                <div className="text-[10px] text-slate-400">
                  Total ₹{metrics.total_estimated_cost_inr} ({metrics.total_llm_calls} LLM calls)
                </div>
              </div>
              <div className="rounded-lg border border-slate-200 bg-slate-50 p-2.5 dark:border-slate-800 dark:bg-slate-800/50">
                <div className="text-[11px] text-slate-500 dark:text-slate-400">
                  Confirmed Deliveries
                </div>
                <div className="mt-0.5 text-sm font-semibold text-slate-900 dark:text-white">
                  {metrics.confirmed_deliveries_count ?? "N/A"}
                </div>
                <div className="text-[10px] text-slate-400">
                  Scheduled actions != delivered
                </div>
              </div>
            </div>
          </div>
        </section>

        <section className="rounded-xl border border-slate-200 bg-white p-4 shadow-sm dark:border-slate-800 dark:bg-slate-900 lg:col-span-7">
          <div className="flex items-center justify-between border-b border-slate-100 pb-2.5 dark:border-slate-800">
            <h2 className="flex items-center gap-1.5 text-xs font-semibold uppercase tracking-wider text-slate-600 dark:text-slate-300">
              <TrendingUp className="h-3.5 w-3.5 text-emerald-600 dark:text-emerald-400" />
              <span>Recovery Cohort Milestones</span>
            </h2>
            <span className="text-[11px] text-slate-500 dark:text-slate-400">
              Independent stage totals
            </span>
          </div>

          <div className="mt-3 grid grid-cols-2 gap-2.5 sm:grid-cols-3">
            {[
              { label: "1. NDR Received", value: milestones.ndr_received, note: "Ingested shipments" },
              { label: "2. Customer Contacted", value: milestones.customer_contacted, note: "Initial outreach sent" },
              { label: "3. Customer Responded", value: milestones.customer_responded, note: "At least 1 customer reply" },
              { label: "4. Action Confirmed", value: milestones.recovery_action_confirmed, note: "Reattempt / Address / Prepaid" },
              { label: "5. TMS Write Succeeded", value: milestones.tms_write_successful, note: "Recovery/RTO syncs (excludes opt-outs)" },
              {
                label: "6. Physical Delivery",
                value: milestones.physical_delivery_confirmed ?? "N/A",
                note: "Awaiting delivery webhook",
              },
            ].map((stage) => (
              <div
                key={stage.label}
                className="rounded-lg border border-slate-200 bg-slate-50 p-3 dark:border-slate-800 dark:bg-slate-800/50"
              >
                <div className="text-[11px] font-medium text-slate-600 dark:text-slate-300">
                  {stage.label}
                </div>
                <div className="mt-1 text-lg font-semibold text-slate-900 dark:text-white">
                  {stage.value}
                </div>
                <div className="text-[10px] text-slate-400">{stage.note}</div>
              </div>
            ))}
          </div>
        </section>
      </div>

      {/* Section 7: Data Visualizations */}
      <div className="grid grid-cols-1 gap-4 lg:grid-cols-12">
        <section className="rounded-xl border border-slate-200 bg-white p-4 shadow-sm dark:border-slate-800 dark:bg-slate-900 lg:col-span-5">
          <h2 className="mb-3 text-xs font-semibold uppercase tracking-wider text-slate-500 dark:text-slate-400">
            Shipment Status Distribution
          </h2>
          <ShipmentStatusDonut breakdown={statusBreakdown} />
        </section>

        <section className="rounded-xl border border-slate-200 bg-white p-4 shadow-sm dark:border-slate-800 dark:bg-slate-900 lg:col-span-7">
          <h2 className="mb-3 text-xs font-semibold uppercase tracking-wider text-slate-500 dark:text-slate-400">
            Persisted Activity Trend (IST Dates)
          </h2>
          <ActivityTrendLineChart points={metrics.activity_trend || []} />
        </section>
      </div>

      <div className="grid grid-cols-1 gap-4 lg:grid-cols-3">
        <section className="rounded-xl border border-slate-200 bg-white p-4 shadow-sm dark:border-slate-800 dark:bg-slate-900">
          <h2 className="mb-3 text-xs font-semibold uppercase tracking-wider text-slate-500 dark:text-slate-400">
            NDR Reason Distribution
          </h2>
          <HorizontalBarSvgChart title="NDR Reasons" items={reasonItems} />
        </section>

        <section className="rounded-xl border border-slate-200 bg-white p-4 shadow-sm dark:border-slate-800 dark:bg-slate-900">
          <h2 className="mb-3 text-xs font-semibold uppercase tracking-wider text-slate-500 dark:text-slate-400">
            Language Distribution
          </h2>
          <HorizontalBarSvgChart title="Languages" items={langItems} />
        </section>

        <section className="rounded-xl border border-slate-200 bg-white p-4 shadow-sm dark:border-slate-800 dark:bg-slate-900">
          <div className="mb-3 flex items-center justify-between">
            <h2 className="flex items-center gap-1.5 text-xs font-semibold uppercase tracking-wider text-slate-500 dark:text-slate-400">
              <Activity className="h-3.5 w-3.5 text-emerald-600 dark:text-emerald-400" />
              <span>AI Decision Source Split</span>
            </h2>
          </div>
          <DecisionSourceChart metrics={metrics} />
        </section>
      </div>

      {/* Recent Shipment Activity Table */}
      <div className="rounded-xl border border-slate-200 bg-white shadow-sm dark:border-slate-800 dark:bg-slate-900">
        <div className="flex items-center justify-between border-b border-slate-200 px-4 py-3 dark:border-slate-800">
          <h2 className="text-xs font-semibold uppercase tracking-wider text-slate-500 dark:text-slate-400">
            Recent Shipment Activity ({allConversations.length})
          </h2>
          <span className="text-[11px] text-slate-400">Click row to inspect conversation</span>
        </div>

        {allConversations.length === 0 ? (
          <div className="p-6 text-center text-xs text-slate-500 dark:text-slate-400">
            No active shipments in database yet. Open Live Operations → Sandbox Demo Tools to ingest
            test NDRs.
          </div>
        ) : (
          <div className="overflow-x-auto">
            <table className="w-full min-w-[680px] text-left text-xs">
              <thead className="border-b border-slate-200 bg-slate-50 text-[11px] font-semibold text-slate-500 dark:border-slate-800 dark:bg-slate-800/60 dark:text-slate-400">
                <tr>
                  <th className="px-4 py-2.5">AWB</th>
                  <th className="px-4 py-2.5">NDR Reason</th>
                  <th className="px-4 py-2.5">Language</th>
                  <th className="px-4 py-2.5">State / Outcome</th>
                  <th className="px-4 py-2.5">Mode</th>
                  <th className="px-4 py-2.5">Customer (Masked)</th>
                  <th className="px-4 py-2.5 text-right">Updated</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-slate-100 dark:divide-slate-800">
                {allConversations.slice(0, 10).map((c) => {
                  const st = getStatusMeta(c.resolved_outcome || c.state);
                  return (
                    <tr
                      key={c.id}
                      onClick={() => onOpenShipment(c.id)}
                      className="cursor-pointer transition hover:bg-slate-50 dark:hover:bg-slate-800/40"
                    >
                      <td className="px-4 py-2.5 font-mono font-semibold text-slate-900 dark:text-white">
                        {c.awb}
                      </td>
                      <td className="px-4 py-2.5 text-slate-600 dark:text-slate-300">
                        {formatReasonLabel(c.reason_code)}
                      </td>
                      <td className="px-4 py-2.5 text-slate-600 dark:text-slate-300">
                        {formatLanguageLabel(c.language)}
                      </td>
                      <td className="px-4 py-2.5">
                        <Badge tone={st.tone}>{st.label}</Badge>
                      </td>
                      <td className="px-4 py-2.5 capitalize text-slate-600 dark:text-slate-300">
                        {c.assigned_mode}
                      </td>
                      <td className="px-4 py-2.5 font-mono text-slate-500 dark:text-slate-400">
                        {c.customer_phone_masked}
                      </td>
                      <td className="px-4 py-2.5 text-right text-slate-400">
                        {formatRelativeTime(c.updated_at)}
                      </td>
                    </tr>
                  );
                })}
              </tbody>
            </table>
          </div>
        )}
      </div>
    </div>
  );
};
