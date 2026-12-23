import React, { useMemo } from "react";
import {
  Activity,
  ArrowUpRight,
  CheckCircle2,
  Clock,
  Info,
  Package,
  RotateCcw,
  UserCog,
  Users,
} from "lucide-react";
import type { ConversationSummary, OpsMetrics } from "../types";
import {
  SOURCE_BADGE,
  formatLanguageLabel,
  formatReasonLabel,
  formatRelativeTime,
  getStatusMeta,
} from "../utils/labels";
import { Badge } from "../components/ui/Badge";
import { KpiCard } from "../components/ui/KpiCard";
import { DashboardSkeleton } from "../components/ui/Skeleton";

interface OverviewPageProps {
  metrics: OpsMetrics | null;
  allConversations: ConversationSummary[];
  actionedKpiTitle: string;
  onOpenShipment: (conversationId: string) => void;
  onNavigateEval: () => void;
}

function countBy(
  items: ConversationSummary[],
  keyFn: (c: ConversationSummary) => string
): Array<{ label: string; count: number }> {
  const counts: Record<string, number> = {};
  for (const item of items) {
    const k = keyFn(item);
    counts[k] = (counts[k] || 0) + 1;
  }
  return Object.entries(counts)
    .map(([label, count]) => ({ label, count }))
    .sort((a, b) => b.count - a.count);
}

export const OverviewPage: React.FC<OverviewPageProps> = ({
  metrics,
  allConversations,
  actionedKpiTitle,
  onOpenShipment,
  onNavigateEval,
}) => {
  const reasonDist = useMemo(
    () => countBy(allConversations, (c) => formatReasonLabel(c.reason_code)),
    [allConversations]
  );
  const statusDist = useMemo(
    () => countBy(allConversations, (c) => (c.shipment_status || "open").replace(/_/g, " ")),
    [allConversations]
  );
  const langDist = useMemo(
    () => countBy(allConversations, (c) => formatLanguageLabel(c.language)),
    [allConversations]
  );

  if (!metrics) {
    return <DashboardSkeleton />;
  }

  const totalSample = allConversations.length;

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
          className="inline-flex items-center gap-1 font-medium text-indigo-600 hover:underline dark:text-indigo-400"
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
          unit={
            metrics.contact_rate_pct !== null ? `(${metrics.contact_rate_pct}%)` : undefined
          }
          subtitle={`Out of ${metrics.total_shipments} ingested`}
          tooltip="Distinct failed shipments with at least one outreach conversation."
          icon={Users}
          accentClass="text-indigo-600 dark:text-indigo-400"
        />
        <KpiCard
          title={actionedKpiTitle}
          value={metrics.actioned_count}
          unit={metrics.actioned_pct !== null ? `(${metrics.actioned_pct}%)` : undefined}
          subtitle={`R:${metrics.scheduled_reattempts_count ?? 0} · A:${
            metrics.address_updates_count ?? 0
          } · P:${metrics.prepaid_conversions_count ?? 0}`}
          tooltip="Shipments where customer confirmed reattempt, address update, or prepaid conversion. Not counted as physically delivered."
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
          subtitle="Excludes no-reply timeouts"
          tooltip="Median minutes from initial outreach to resolved conversation state."
          icon={Clock}
          accentClass="text-indigo-600 dark:text-indigo-400"
        />
        <KpiCard
          title="RTO Confirmed"
          value={metrics.rto_count}
          subtitle={`${metrics.opted_out_count} opted out (STOP)`}
          tooltip="Shipments explicitly confirmed by customers for return-to-origin."
          icon={RotateCcw}
          accentClass="text-red-600 dark:text-red-400"
        />
        <KpiCard
          title="Human Escalations"
          value={metrics.human_escalated_count}
          subtitle="Active human operator queue"
          tooltip="Conversations currently assigned to Human Operations."
          icon={UserCog}
          accentClass="text-amber-600 dark:text-amber-400"
        />
      </div>

      {/* Distributions from Live Shipments */}
      <div className="grid grid-cols-1 gap-4 lg:grid-cols-3">
        {[
          { title: "NDR Reason Distribution", rows: reasonDist, bar: "bg-indigo-600" },
          { title: "Shipment Status Breakdown", rows: statusDist, bar: "bg-emerald-600" },
          { title: "Language Distribution", rows: langDist, bar: "bg-slate-700 dark:bg-slate-400" },
        ].map((panel) => (
          <div
            key={panel.title}
            className="rounded-xl border border-slate-200 bg-white p-4 shadow-sm dark:border-slate-800 dark:bg-slate-900"
          >
            <div className="flex items-center justify-between">
              <h2 className="text-xs font-semibold uppercase tracking-wider text-slate-500 dark:text-slate-400">
                {panel.title}
              </h2>
              <span className="text-[11px] text-slate-400">
                {totalSample} loaded
              </span>
            </div>
            {panel.rows.length === 0 ? (
              <p className="mt-6 text-center text-xs text-slate-400">No live records loaded yet.</p>
            ) : (
              <div className="mt-3.5 space-y-2.5">
                {panel.rows.map((row) => {
                  const pct = totalSample > 0 ? Math.round((row.count / totalSample) * 100) : 0;
                  return (
                    <div key={row.label} className="space-y-1 text-xs">
                      <div className="flex items-center justify-between gap-2">
                        <span className="truncate font-medium text-slate-700 dark:text-slate-200">
                          {row.label}
                        </span>
                        <span className="shrink-0 font-mono text-[11px] text-slate-500 dark:text-slate-400">
                          {row.count} ({pct}%)
                        </span>
                      </div>
                      <div className="h-1.5 w-full overflow-hidden rounded-full bg-slate-100 dark:bg-slate-800">
                        <div
                          className={`h-full rounded-full ${panel.bar}`}
                          style={{ width: `${pct}%` }}
                        />
                      </div>
                    </div>
                  );
                })}
              </div>
            )}
          </div>
        ))}
      </div>

      {/* Live Gate Usage + Data Separation Comparison */}
      <div className="grid grid-cols-1 gap-4 lg:grid-cols-12">
        <div className="rounded-xl border border-slate-200 bg-white p-4 shadow-sm dark:border-slate-800 dark:bg-slate-900 lg:col-span-5">
          <div className="flex items-center justify-between border-b border-slate-100 pb-2.5 dark:border-slate-800">
            <h2 className="flex items-center gap-1.5 text-xs font-semibold uppercase tracking-wider text-slate-600 dark:text-slate-300">
              <Activity className="h-3.5 w-3.5 text-emerald-600 dark:text-emerald-400" />
              <span>Live Reply Source Split (DB)</span>
            </h2>
            <span className="text-[11px] font-medium text-slate-500 dark:text-slate-400">
              Agent &amp; Ops replies only
            </span>
          </div>
          <div className="mt-3 grid grid-cols-2 gap-2.5 sm:grid-cols-3">
            {Object.entries(metrics.gate_breakdown).map(([src, cnt]) => (
              <div
                key={src}
                className="rounded-lg border border-slate-200 bg-slate-50 px-3 py-2 dark:border-slate-800 dark:bg-slate-800/60"
              >
                <div className="text-[11px] font-medium text-slate-600 dark:text-slate-300">
                  {SOURCE_BADGE[src]?.label || src.replace(/_/g, " ")}
                </div>
                <div className="mt-0.5 text-lg font-semibold text-slate-900 dark:text-white">
                  {cnt}
                </div>
              </div>
            ))}
          </div>
        </div>

        <div className="rounded-xl border border-slate-200 bg-white p-4 shadow-sm dark:border-slate-800 dark:bg-slate-900 lg:col-span-7">
          <h2 className="border-b border-slate-100 pb-2.5 text-xs font-semibold uppercase tracking-wider text-slate-600 dark:text-slate-300 dark:border-slate-800">
            Live Operations vs. Confirmed Delivery &amp; Benchmark Targets
          </h2>
          <div className="mt-3 grid grid-cols-1 gap-3 sm:grid-cols-3">
            <div className="rounded-lg border border-slate-200 bg-slate-50 p-3 dark:border-slate-800 dark:bg-slate-800/50">
              <div className="text-[11px] font-medium text-slate-600 dark:text-slate-300">
                Confirmed Deliveries
              </div>
              <div className="mt-1 text-base font-semibold text-slate-900 dark:text-white">
                {metrics.confirmed_deliveries_count ?? "N/A"}
              </div>
              <p className="mt-1 text-[11px] leading-4 text-slate-600 dark:text-slate-300">
                Scheduled actions are not counted as physically delivered.
              </p>
            </div>
            <div className="rounded-lg border border-slate-200 bg-slate-50 p-3 dark:border-slate-800 dark:bg-slate-800/50">
              <div className="text-[11px] font-medium text-slate-600 dark:text-slate-300">
                Est. Cost / Actioned (AI)
              </div>
              <div className="mt-1 text-base font-semibold text-slate-900 dark:text-white">
                {metrics.cost_per_actioned_shipment_inr !== null &&
                metrics.cost_per_actioned_shipment_inr !== undefined
                  ? `₹${metrics.cost_per_actioned_shipment_inr}`
                  : "N/A"}
              </div>
              <p className="mt-1 text-[11px] leading-4 text-slate-600 dark:text-slate-300">
                {metrics.total_llm_calls} Gemini calls · Confirmed Cost / Rescue: N/A
              </p>
            </div>
            <div className="rounded-lg border border-slate-200 bg-slate-50 p-3 dark:border-slate-800 dark:bg-slate-800/50">
              <div className="text-[11px] font-medium text-slate-600 dark:text-slate-300">
                Pilot Rollout Targets
              </div>
              <div className="mt-1 text-xs font-semibold text-slate-900 dark:text-white">
                &lt;24% RTO · &gt;70% Reattempt
              </div>
              <p className="mt-1 text-[11px] leading-4 text-slate-600 dark:text-slate-300">
                &lt;30m initial contact · &lt;2h median resolve · &lt;₹10 target
              </p>
            </div>
          </div>
        </div>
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
