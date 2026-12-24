import React, { useState } from "react";
import {
  Activity,
  AlertTriangle,
  CheckCircle2,
  ChevronDown,
  ChevronUp,
  Clock,
  Database,
  KeyRound,
  Lock,
  Radio,
  RefreshCw,
  Server,
  ShieldAlert,
  XCircle,
} from "lucide-react";
import type {
  IntegrationsHealthResponse,
  OpsAuthStatus,
  RuntimeStatusResponse,
} from "../types";
import { formatIstTimestamp } from "../utils/labels";
import { Badge } from "../components/ui/Badge";

interface SystemHealthPageProps {
  authStatus: OpsAuthStatus | null;
  runtimeStatus: RuntimeStatusResponse | null;
  integrationsHealth: IntegrationsHealthResponse | null;
  healthLoading?: boolean;
  onRefreshHealth?: () => void;
  evalAvailable: boolean | null;
  scopeNotice: string;
}

type VisualStatus = {
  label: string;
  tone: "emerald" | "amber" | "red" | "slate" | "indigo";
  icon: "ok" | "warn" | "err" | "off";
};

function mapHealthVisual(
  status: string,
  opts?: { stale?: boolean; fallbackDisabled?: boolean }
): VisualStatus {
  if (opts?.fallbackDisabled || status === "disabled_by_design") {
    return { label: "Disabled by design", tone: "slate", icon: "off" };
  }
  if (status === "no_reconciliation_recorded") {
    return { label: "No reconciliation recorded", tone: "slate", icon: "off" };
  }
  if (status === "historical_timestamp_unavailable") {
    return { label: "Historical Activity — Timestamp Unavailable", tone: "amber", icon: "warn" };
  }
  if (status === "recently_verified" || status === "recently_successful" || status === "polling_active") {
    if (opts?.stale) {
      return { label: "Stale Evidence (>24h)", tone: "amber", icon: "warn" };
    }
    return { label: "Verified Recently", tone: "emerald", icon: "ok" };
  }
  if (status === "stale_evidence") {
    return { label: "Stale Evidence (>24h)", tone: "amber", icon: "warn" };
  }
  if (status === "configured_unverified" || status === "never_verified" || status === "idle_or_unverified") {
    return { label: "Configured — Awaiting Verification", tone: "amber", icon: "warn" };
  }
  if (status === "manual_only_schedule_unverified") {
    return { label: "Manual Run Only — Schedule Unverified", tone: "amber", icon: "warn" };
  }
  if (status === "not_applicable") {
    return { label: "Not Applicable", tone: "slate", icon: "off" };
  }
  if (status === "skipped") {
    return { label: "Lock Skipped / Limited", tone: "amber", icon: "warn" };
  }
  if (status === "rate_limited") {
    return { label: "Rate Limited", tone: "red", icon: "err" };
  }
  if (status === "last_attempt_failed" || status === "failed") {
    return { label: "Last Attempt Failed", tone: "red", icon: "err" };
  }
  if (status === "unavailable") {
    return { label: "Not Configured", tone: "slate", icon: "off" };
  }
  return { label: status.replace(/_/g, " "), tone: "slate", icon: "warn" };
}

function StatusIcon({ kind }: { kind: VisualStatus["icon"] }) {
  if (kind === "ok") return <CheckCircle2 className="h-3.5 w-3.5 text-emerald-600 dark:text-emerald-400" />;
  if (kind === "warn") return <AlertTriangle className="h-3.5 w-3.5 text-amber-600 dark:text-amber-400" />;
  if (kind === "err") return <XCircle className="h-3.5 w-3.5 text-red-600 dark:text-red-400" />;
  return <Clock className="h-3.5 w-3.5 text-slate-500 dark:text-slate-400" />;
}

export const SystemHealthPage: React.FC<SystemHealthPageProps> = ({
  authStatus,
  runtimeStatus,
  integrationsHealth,
  healthLoading = false,
  onRefreshHealth,
  evalAvailable,
  scopeNotice,
}) => {
  const [expandedSection, setExpandedSection] = useState<string | null>(null);
  const ih = integrationsHealth;

  const dbVis = ih
    ? mapHealthVisual(ih.database.status)
    : runtimeStatus?.database_dialect
    ? { label: "Configured", tone: "amber" as const, icon: "warn" as const }
    : { label: "Unverified", tone: "slate" as const, icon: "off" as const };

  const gemVis = ih
    ? mapHealthVisual(ih.gemini.status, { stale: ih.gemini.stale })
    : { label: runtimeStatus?.gemini_configured ? "Configured (Unverified)" : "Unavailable", tone: "amber" as const, icon: "warn" as const };

  const tmsReadVis = ih
    ? mapHealthVisual(ih.tms.read_connectivity.status, { stale: ih.tms.read_connectivity.stale })
    : { label: "Unverified", tone: "amber" as const, icon: "warn" as const };
  const tmsWriteVis = ih
    ? mapHealthVisual(ih.tms.write_connectivity.status, { stale: ih.tms.write_connectivity.stale })
    : { label: "Unverified", tone: "amber" as const, icon: "warn" as const };
  const tmsRecVis = ih
    ? mapHealthVisual(ih.tms.reconciliation.status, { stale: ih.tms.reconciliation.stale })
    : { label: "Unverified", tone: "amber" as const, icon: "warn" as const };

  const schedVis = ih
    ? mapHealthVisual(ih.scheduler.status, { stale: ih.scheduler.stale })
    : { label: "Unverified", tone: "amber" as const, icon: "warn" as const };

  const pollingVis = ih
    ? mapHealthVisual(ih.ingestion.polling_status)
    : { label: "Idle / Unverified", tone: "slate" as const, icon: "off" as const };

  return (
    <div className="space-y-5">
      {/* Header Control Bar */}
      <div className="flex flex-wrap items-center justify-between gap-3 rounded-xl border border-slate-200 bg-white px-4 py-3 shadow-sm dark:border-slate-800 dark:bg-slate-900">
        <div>
          <h2 className="text-sm font-semibold text-slate-900 dark:text-white">
            Live Integration Observability &amp; Runtime Health
          </h2>
          <p className="mt-0.5 text-xs text-slate-500 dark:text-slate-400">
            Reports genuine persisted outcomes &amp; read-only DB probe latency. API key presence alone
            never produces a green status badge.
            {ih?.checked_at ? ` · Last checked: ${formatIstTimestamp(ih.checked_at)} IST` : ""}
          </p>
        </div>

        <div className="flex items-center gap-2">
          {ih?.is_demo && <Badge tone="indigo">Synthetic Demo Telemetry</Badge>}
          {onRefreshHealth && (
            <button
              type="button"
              disabled={healthLoading}
              onClick={onRefreshHealth}
              className="inline-flex h-8 items-center gap-1.5 rounded-lg border border-slate-200 bg-slate-50 px-3 text-xs font-medium text-slate-700 transition hover:bg-slate-100 disabled:opacity-50 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-indigo-500 dark:border-slate-700 dark:bg-slate-800 dark:text-slate-200 dark:hover:bg-slate-700"
            >
              <RefreshCw className={`h-3.5 w-3.5 ${healthLoading ? "animate-spin" : ""}`} />
              <span>{healthLoading ? "Checking..." : "Refresh Health"}</span>
            </button>
          )}
        </div>
      </div>

      {healthLoading && !ih ? (
        <div className="grid grid-cols-1 gap-4 lg:grid-cols-2">
          {[1, 2, 3, 4].map((i) => (
            <div
              key={i}
              className="h-44 animate-pulse rounded-xl border border-slate-200 bg-white p-5 dark:border-slate-800 dark:bg-slate-900"
            />
          ))}
        </div>
      ) : (
        <div className="grid grid-cols-1 gap-4 lg:grid-cols-2">
          {/* 4A — Database Health */}
          <section className="rounded-xl border border-slate-200 bg-white p-5 shadow-sm dark:border-slate-800 dark:bg-slate-900">
            <div className="flex items-start justify-between gap-3">
              <div className="flex items-center gap-2.5">
                <div className="rounded-lg bg-slate-100 p-2 text-slate-700 dark:bg-slate-800 dark:text-slate-300">
                  <Database className="h-4 w-4" />
                </div>
                <div>
                  <h3 className="text-xs font-semibold text-slate-900 dark:text-white">
                    Database Persistence ({ih?.database.provider || runtimeStatus?.database_dialect || "Unavailable"})
                  </h3>
                  <p className="text-[11px] text-slate-500 dark:text-slate-400">
                    Read-only SQL <code className="font-mono">SELECT 1</code> health check · No credentials exposed
                  </p>
                </div>
              </div>
              <Badge tone={dbVis.tone}>
                <StatusIcon kind={dbVis.icon} />
                <span className="ml-1">{dbVis.label}</span>
              </Badge>
            </div>

            <dl className="mt-4 grid grid-cols-2 gap-3 text-xs">
              <div className="rounded-lg bg-slate-50 p-2.5 dark:bg-slate-800/50">
                <dt className="text-[11px] text-slate-500 dark:text-slate-400">Connectivity</dt>
                <dd className="mt-0.5 font-semibold text-slate-900 dark:text-white">
                  {ih ? (ih.database.connected ? "Connected" : "Disconnected") : "Unverified"}
                </dd>
              </div>
              <div className="rounded-lg bg-slate-50 p-2.5 dark:bg-slate-800/50">
                <dt className="text-[11px] text-slate-500 dark:text-slate-400">Query Latency</dt>
                <dd className="mt-0.5 font-mono font-semibold text-slate-900 dark:text-white">
                  {ih?.database.latency_ms !== null && ih?.database.latency_ms !== undefined
                    ? `${ih.database.latency_ms} ms`
                    : "N/A"}
                </dd>
              </div>
              <div className="rounded-lg bg-slate-50 p-2.5 dark:bg-slate-800/50">
                <dt className="text-[11px] text-slate-500 dark:text-slate-400">Last Verified (IST)</dt>
                <dd className="mt-0.5 text-[11px] font-medium text-slate-800 dark:text-slate-200">
                  {ih?.database.last_verified_at ? formatIstTimestamp(ih.database.last_verified_at) : "Never verified"}
                </dd>
              </div>
              <div className="rounded-lg bg-slate-50 p-2.5 dark:bg-slate-800/50">
                <dt className="text-[11px] text-slate-500 dark:text-slate-400">Error Category</dt>
                <dd className="mt-0.5 font-mono text-[11px] text-slate-700 dark:text-slate-300">
                  {ih?.database.error_category || "None"}
                </dd>
              </div>
            </dl>
          </section>

          {/* 4B — Gemini Health */}
          <section className="rounded-xl border border-slate-200 bg-white p-5 shadow-sm dark:border-slate-800 dark:bg-slate-900">
            <div className="flex items-start justify-between gap-3">
              <div className="flex items-center gap-2.5">
                <div className="rounded-lg bg-slate-100 p-2 text-slate-700 dark:bg-slate-800 dark:text-slate-300">
                  <Activity className="h-4 w-4" />
                </div>
                <div>
                  <h3 className="text-xs font-semibold text-slate-900 dark:text-white">
                    Gemini Gate 3 AI Provider
                  </h3>
                  <p className="text-[11px] text-slate-500 dark:text-slate-400">
                    Model: <code className="font-mono">{ih?.gemini.model || runtimeStatus?.gemini_model || "Unavailable"}</code>{" "}
                    ({ih?.gemini.model_source || runtimeStatus?.gemini_model_source || "unknown"})
                  </p>
                </div>
              </div>
              <Badge tone={gemVis.tone}>
                <StatusIcon kind={gemVis.icon} />
                <span className="ml-1">{gemVis.label}</span>
              </Badge>
            </div>

            <dl className="mt-4 grid grid-cols-2 gap-3 text-xs sm:grid-cols-4">
              <div className="rounded-lg bg-slate-50 p-2.5 dark:bg-slate-800/50">
                <dt className="text-[11px] text-slate-500 dark:text-slate-400">Verified Calls</dt>
                <dd className="mt-0.5 font-semibold text-slate-900 dark:text-white">
                  {ih ? `${ih.gemini.verified_successful_calls ?? ih.gemini.successful_calls} ok / ${ih.gemini.failed_calls} fail` : "N/A"}
                </dd>
              </div>
              <div className="rounded-lg bg-slate-50 p-2.5 dark:bg-slate-800/50">
                <dt className="text-[11px] text-slate-500 dark:text-slate-400">DB Invocations</dt>
                <dd className="mt-0.5 font-semibold text-slate-900 dark:text-white">
                  {ih ? `${ih.gemini.historical_invocations_db ?? ih.gemini.fallback_invocations_db}` : "N/A"}
                </dd>
              </div>
              <div className="rounded-lg bg-slate-50 p-2.5 dark:bg-slate-800/50">
                <dt className="text-[11px] text-slate-500 dark:text-slate-400">AI Replies / Other</dt>
                <dd className="mt-0.5 font-semibold text-slate-900 dark:text-white">
                  {ih ? `${ih.gemini.successful_ai_replies_db} / ${ih.gemini.non_reply_or_rejected_calls_db ?? 0}` : "N/A"}
                </dd>
              </div>
              <div className="rounded-lg bg-slate-50 p-2.5 dark:bg-slate-800/50">
                <dt className="text-[11px] text-slate-500 dark:text-slate-400">Est. Token Cost</dt>
                <dd className="mt-0.5 font-mono font-semibold text-slate-900 dark:text-white">
                  {ih ? `₹${ih.gemini.estimated_cost_inr}` : "N/A"}
                </dd>
              </div>
            </dl>
            <div className="mt-3 flex flex-wrap items-center justify-between gap-2 text-[11px] text-slate-500 dark:text-slate-400">
              <span>
                Last Success (IST):{" "}
                <strong>
                  {ih?.gemini.last_success_at
                    ? formatIstTimestamp(ih.gemini.last_success_at)
                    : (ih?.gemini.historical_invocations_db ?? 0) > 0
                    ? "Unavailable (legacy DB calls lack telemetry timestamp)"
                    : "Never verified"}
                </strong>
              </span>
              <span>
                Error: <code className="font-mono">{ih?.gemini.last_error_category || "None"}</code>
              </span>
            </div>
          </section>

          {/* 4C — Official TMS Health (Read / Write / Reconcile separated) */}
          <section className="rounded-xl border border-slate-200 bg-white p-5 shadow-sm dark:border-slate-800 dark:bg-slate-900">
            <div className="flex items-start justify-between gap-3">
              <div className="flex items-center gap-2.5">
                <div className="rounded-lg bg-slate-100 p-2 text-slate-700 dark:bg-slate-800 dark:text-slate-300">
                  <KeyRound className="h-4 w-4" />
                </div>
                <div>
                  <h3 className="text-xs font-semibold text-slate-900 dark:text-white">
                    Official TMS Sandbox Connectivity
                  </h3>
                  <p className="text-[11px] text-slate-500 dark:text-slate-400">
                    Read fetch, idempotent write-back, and lost-response reconciliation tracked separately
                  </p>
                </div>
              </div>
              <Badge tone={tmsWriteVis.tone}>
                <StatusIcon kind={tmsWriteVis.icon} />
                <span className="ml-1">{tmsWriteVis.label}</span>
              </Badge>
            </div>

            <div className="mt-4 space-y-2 text-xs">
              {[
                {
                  name: "NDR & Shipment Read (GET)",
                  vis: tmsReadVis,
                  ts: ih?.tms.read_connectivity.last_success_at,
                  meta: ih
                    ? `Failures: ${ih.tms.read_connectivity.recent_failures} · Retries: ${ih.tms.read_connectivity.retry_count}`
                    : "Unverified",
                },
                {
                  name: "Idempotent Write-Back (POST)",
                  vis: tmsWriteVis,
                  ts: ih?.tms.write_connectivity.last_success_at,
                  meta: ih
                    ? `Succeeded DB writes: ${ih.tms.write_connectivity.persisted_succeeded_writes} · Retries: ${ih.tms.write_connectivity.retry_count}`
                    : "Unverified",
                },
                {
                  name: "Timeout / Drop Reconciliation",
                  vis: tmsRecVis,
                  ts: ih?.tms.reconciliation.last_success_at,
                  meta: ih
                    ? ih.tms.reconciliation.persisted_reconciled_count === 0 &&
                      ih.tms.reconciliation.status === "no_reconciliation_recorded"
                      ? "No reconciliation events required yet"
                      : `Persisted reconciled writes: ${ih.tms.reconciliation.persisted_reconciled_count}`
                    : "Unverified",
                },
              ].map((sub) => (
                <div
                  key={sub.name}
                  className="flex flex-wrap items-center justify-between gap-2 rounded-lg border border-slate-200 bg-slate-50 px-3 py-2 dark:border-slate-800 dark:bg-slate-800/50"
                >
                  <div>
                    <div className="font-semibold text-slate-800 dark:text-slate-200">{sub.name}</div>
                    <div className="text-[11px] text-slate-500 dark:text-slate-400">
                      {sub.meta} · Last OK: {sub.ts ? formatIstTimestamp(sub.ts) : sub.vis.label === "No reconciliation recorded" ? "None recorded" : "Never verified"}
                    </div>
                  </div>
                  <Badge tone={sub.vis.tone}>{sub.vis.label}</Badge>
                </div>
              ))}
            </div>
          </section>

          {/* 4D & 4E — Automation, Scheduler & Ingestion Mode */}
          <section className="rounded-xl border border-slate-200 bg-white p-5 shadow-sm dark:border-slate-800 dark:bg-slate-900">
            <div className="flex items-start justify-between gap-3">
              <div className="flex items-center gap-2.5">
                <div className="rounded-lg bg-slate-100 p-2 text-slate-700 dark:bg-slate-800 dark:text-slate-300">
                  <Radio className="h-4 w-4" />
                </div>
                <div>
                  <h3 className="text-xs font-semibold text-slate-900 dark:text-white">
                    Automation, Scheduler &amp; Ingestion Mode
                  </h3>
                  <p className="text-[11px] text-slate-500 dark:text-slate-400">
                    {ih?.scheduler.automation_method || "External scheduler"} · Internal worker:{" "}
                    {runtimeStatus?.background_worker_enabled
                      ? "Active"
                      : "Disabled by design — External scheduler configured"}
                  </p>
                </div>
              </div>
              <Badge tone={schedVis.tone}>
                <StatusIcon kind={schedVis.icon} />
                <span className="ml-1">{schedVis.label}</span>
              </Badge>
            </div>

            <dl className="mt-4 grid grid-cols-2 gap-2.5 text-xs">
              <div className="rounded-lg bg-slate-50 p-2.5 dark:bg-slate-800/50">
                <dt className="text-[11px] text-slate-500 dark:text-slate-400">Schedule / Lock Mode</dt>
                <dd className="mt-0.5 text-[11px] font-semibold text-slate-800 dark:text-slate-200">
                  {ih?.scheduler.configured_schedule || "Unconfigured"} · {ih?.scheduler.concurrency_mode || "unknown"}
                </dd>
              </div>
              <div className="rounded-lg bg-slate-50 p-2.5 dark:bg-slate-800/50">
                <dt className="text-[11px] text-slate-500 dark:text-slate-400">Trigger Source &amp; Duration</dt>
                <dd className="mt-0.5 text-[11px] font-semibold text-slate-800 dark:text-slate-200">
                  {ih?.scheduler.last_trigger_source || "none_recorded"}
                  {ih?.scheduler.last_duration_ms !== null && ih?.scheduler.last_duration_ms !== undefined
                    ? ` (${ih.scheduler.last_duration_ms} ms)`
                    : ""}
                </dd>
              </div>
              <div className="rounded-lg bg-slate-50 p-2.5 dark:bg-slate-800/50">
                <dt className="text-[11px] text-slate-500 dark:text-slate-400">Last Maintenance Success</dt>
                <dd className="mt-0.5 text-[11px] font-medium text-slate-800 dark:text-slate-200">
                  {ih?.scheduler.last_success_at ? formatIstTimestamp(ih.scheduler.last_success_at) : "Never verified"}
                </dd>
              </div>
              <div className="rounded-lg bg-slate-50 p-2.5 dark:bg-slate-800/50">
                <dt className="text-[11px] text-slate-500 dark:text-slate-400">Ingestion Mode</dt>
                <dd className="mt-0.5 flex flex-wrap items-center gap-1.5">
                  <Badge tone={pollingVis.tone}>{ih?.ingestion.mode || "Polling"}</Badge>
                  <Badge tone={runtimeStatus?.webhook_enabled ? "amber" : "slate"}>
                    {runtimeStatus?.webhook_enabled
                      ? "Webhook: Configured"
                      : "Disabled by design — Polling mode configured"}
                  </Badge>
                </dd>
              </div>
            </dl>

            {ih && (
              <div className="mt-3">
                <button
                  type="button"
                  onClick={() =>
                    setExpandedSection((prev) => (prev === "sched" ? null : "sched"))
                  }
                  className="inline-flex items-center gap-1 text-[11px] font-medium text-indigo-600 hover:underline dark:text-indigo-400"
                >
                  {expandedSection === "sched" ? (
                    <>
                      <ChevronUp className="h-3.5 w-3.5" /> Hide last scheduler run metrics
                    </>
                  ) : (
                    <>
                      <ChevronDown className="h-3.5 w-3.5" /> Show last scheduler run metrics
                    </>
                  )}
                </button>
                {expandedSection === "sched" && (
                  <div className="mt-2 rounded-lg border border-slate-200 bg-slate-50 p-3 font-mono text-[11px] text-slate-700 dark:border-slate-800 dark:bg-slate-800/50 dark:text-slate-300">
                    NDRs fetched: {ih.scheduler.last_counts.ndrs_fetched ?? "N/A"} · New:{" "}
                    {ih.scheduler.last_counts.new_ndrs ?? "N/A"} · Existing:{" "}
                    {ih.scheduler.last_counts.existing_ndrs ?? "N/A"} · Reminded:{" "}
                    {ih.scheduler.last_counts.reminders_sent ?? "N/A"} · Escalated:{" "}
                    {ih.scheduler.last_counts.human_escalations ?? "N/A"} · Failures:{" "}
                    {ih.scheduler.last_counts.failures ?? "N/A"}
                  </div>
                )}
              </div>
            )}
          </section>
        </div>
      )}

      {/* Runtime, Eval & Security Notes */}
      <section className="rounded-xl border border-slate-200 bg-white p-5 text-xs shadow-sm dark:border-slate-800 dark:bg-slate-900">
        <div className="flex flex-wrap items-center justify-between gap-3 border-b border-slate-100 pb-3 dark:border-slate-800">
          <div className="flex items-center gap-2 font-semibold text-slate-900 dark:text-white">
            <Server className="h-4 w-4 text-slate-500" />
            <span>Runtime Environment &amp; Access Scope</span>
          </div>
          <div className="flex flex-wrap items-center gap-2">
            <Badge tone="slate">Env: {runtimeStatus?.app_env || authStatus?.app_env || "unknown"}</Badge>
            <Badge tone={evalAvailable ? "indigo" : "amber"}>
              <Lock className="mr-1 h-3 w-3" />
              Offline Eval Snapshot: {evalAvailable === null ? "Unknown" : evalAvailable ? "Available" : "Absent"}
            </Badge>
          </div>
        </div>
        <ul className="mt-3 space-y-1.5 leading-5 text-slate-600 dark:text-slate-300">
          <li>
            • <strong>Operator Scope:</strong> {scopeNotice}
          </li>
          <li>
            • <strong>Webhook Posture:</strong>{" "}
            <ShieldAlert className="mr-1 inline h-3.5 w-3.5 text-slate-400" />
            Inbound webhook receiver remains disabled by default because the TMS sandbox omits HMAC
            signatures; recovery relies on bounded polling + idempotent write-backs.
          </li>
        </ul>
      </section>
    </div>
  );
};
