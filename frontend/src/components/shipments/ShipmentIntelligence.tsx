import React, { useState } from "react";
import {
  Activity,
  CheckCircle2,
  ChevronDown,
  ChevronRight,
  Clock,
  KeyRound,
  Package,
  ShieldAlert,
  UserCog,
} from "lucide-react";
import type { ConversationDetail } from "../../types";
import {
  TIMELINE_LABELS,
  formatActionLabel,
  formatIstTimestamp,
  formatReasonLabel,
  getStatusMeta,
} from "../../utils/labels";
import { Badge } from "../ui/Badge";

interface ShipmentIntelligenceProps {
  detail: ConversationDetail | null;
}

export const ShipmentIntelligence: React.FC<ShipmentIntelligenceProps> = ({ detail }) => {
  const [expandedEventId, setExpandedEventId] = useState<number | null>(null);

  if (!detail) {
    return (
      <section className="flex h-full min-h-[240px] flex-col items-center justify-center rounded-xl border border-slate-200 bg-white p-6 text-center shadow-sm dark:border-slate-800 dark:bg-slate-900">
        <Package className="h-7 w-7 text-slate-300 dark:text-slate-600" />
        <p className="mt-2 text-xs text-slate-500 dark:text-slate-400">
          Shipment intelligence and TMS audit trail appear here once selected.
        </p>
      </section>
    );
  }

  const { shipment: ship, conversation: conv, timeline, idempotency_records } = detail;
  const shipStatusMeta = getStatusMeta(ship.status);

  return (
    <section
      aria-label="Shipment intelligence panel"
      className="rq-scroll h-full space-y-3 overflow-y-auto pr-0.5"
    >
      {/* Shipment Overview Card */}
      <div className="rounded-xl border border-slate-200 bg-white p-4 shadow-sm dark:border-slate-800 dark:bg-slate-900">
        <div className="flex items-center justify-between gap-2 border-b border-slate-100 pb-2.5 dark:border-slate-800">
          <h3 className="text-xs font-semibold uppercase tracking-wider text-slate-500 dark:text-slate-400">
            Shipment Intelligence (PII Masked)
          </h3>
          <Badge tone={shipStatusMeta.tone}>{shipStatusMeta.label}</Badge>
        </div>

        <dl className="mt-3 space-y-2 text-xs">
          <div className="flex items-center justify-between gap-2">
            <dt className="text-slate-500 dark:text-slate-400">AWB</dt>
            <dd className="font-mono font-semibold text-slate-900 dark:text-white">{ship.awb}</dd>
          </div>
          <div className="flex items-center justify-between gap-2">
            <dt className="text-slate-500 dark:text-slate-400">Brand</dt>
            <dd className="font-medium text-slate-800 dark:text-slate-200">
              {ship.brand || "Unknown"}
            </dd>
          </div>
          <div className="flex items-start justify-between gap-2">
            <dt className="text-slate-600 dark:text-slate-300">NDR Reason</dt>
            <dd className="text-right">
              <div className="font-medium text-slate-900 dark:text-white">
                {formatReasonLabel(ship.reason_code)}
              </div>
              {ship.reason_code && (
                <div className="font-mono text-[11px] text-slate-500 dark:text-slate-400">
                  {ship.reason_code}
                </div>
              )}
            </dd>
          </div>
          <div className="flex items-center justify-between gap-2">
            <dt className="text-slate-600 dark:text-slate-300">Payment / COD</dt>
            <dd className="font-medium text-slate-900 dark:text-slate-100">
              {(ship.payment_mode || "COD").toUpperCase()}
              {ship.cod_amount ? ` · ₹${ship.cod_amount}` : ""}
            </dd>
          </div>
          <div className="flex items-center justify-between gap-2">
            <dt className="text-slate-600 dark:text-slate-300">Customer Phone</dt>
            <dd className="font-mono text-xs text-slate-800 dark:text-slate-200">
              {ship.customer_phone_masked}
            </dd>
          </div>
          <div className="flex items-center justify-between gap-2">
            <dt className="text-slate-600 dark:text-slate-300">Destination</dt>
            <dd className="text-slate-800 dark:text-slate-200">
              {ship.city || "Unknown"} · {ship.pincode || "------"}
            </dd>
          </div>
          <div className="flex items-center justify-between gap-2">
            <dt className="text-slate-600 dark:text-slate-300">Pending Action</dt>
            <dd className="font-medium text-slate-900 dark:text-white">
              {formatActionLabel(conv.pending_action)}
            </dd>
          </div>
        </dl>
      </div>

      {/* Chronological Event Timeline */}
      <div className="rounded-xl border border-slate-200 bg-white p-4 shadow-sm dark:border-slate-800 dark:bg-slate-900">
        <div className="flex items-center justify-between border-b border-slate-100 pb-2.5 dark:border-slate-800">
          <h3 className="text-xs font-semibold uppercase tracking-wider text-slate-500 dark:text-slate-400">
            Activity Timeline
          </h3>
          <span className="text-[11px] text-slate-400">{timeline.length} events</span>
        </div>

        <ol className="mt-3 space-y-3">
          {timeline.map((ev) => {
            const meta = TIMELINE_LABELS[ev.event_type] || {
              title: ev.event_type.replace(/_/g, " "),
              tone: "slate",
            };
            const isExpanded = expandedEventId === ev.id;
            const hasMeta = Boolean(ev.metadata && Object.keys(ev.metadata).length > 0);
            const Icon =
              meta.tone === "emerald"
                ? CheckCircle2
                : meta.tone === "red"
                ? ShieldAlert
                : meta.tone === "indigo"
                ? UserCog
                : meta.tone === "amber"
                ? Clock
                : Activity;

            return (
              <li
                key={ev.id}
                className="relative pl-6 before:absolute before:left-[9px] before:top-5 before:h-[calc(100%-8px)] before:w-px before:bg-slate-200 last:before:hidden dark:before:bg-slate-800"
              >
                <span className="absolute left-0 top-0.5 flex h-5 w-5 items-center justify-center rounded-full border border-slate-200 bg-white dark:border-slate-700 dark:bg-slate-800">
                  <Icon className="h-3 w-3 text-slate-600 dark:text-slate-300" />
                </span>

                <div className="flex items-start justify-between gap-2">
                  <span className="text-xs font-medium text-slate-900 dark:text-white">
                    {meta.title}
                  </span>
                  <span className="shrink-0 text-[11px] text-slate-500 dark:text-slate-400">
                    {formatIstTimestamp(ev.created_at)}
                  </span>
                </div>
                <p className="mt-0.5 text-xs leading-4 text-slate-600 dark:text-slate-300">
                  {ev.summary}
                </p>

                {hasMeta && (
                  <button
                    type="button"
                    onClick={() => setExpandedEventId(isExpanded ? null : ev.id)}
                    className="mt-1 inline-flex items-center gap-0.5 text-[11px] font-medium text-indigo-600 hover:underline dark:text-indigo-400"
                  >
                    {isExpanded ? (
                      <ChevronDown className="h-3 w-3" />
                    ) : (
                      <ChevronRight className="h-3 w-3" />
                    )}
                    <span>Technical details</span>
                  </button>
                )}

                {isExpanded && ev.metadata && (
                  <pre className="mt-1.5 overflow-x-auto rounded-md border border-slate-200 bg-slate-50 p-2 font-mono text-[10px] text-slate-600 dark:border-slate-700 dark:bg-slate-800 dark:text-slate-300">
                    {JSON.stringify(ev.metadata, null, 2)}
                  </pre>
                )}
              </li>
            );
          })}
        </ol>
      </div>

      {/* TMS Synchronization & Idempotency Ledger */}
      <div className="rounded-xl border border-slate-200 bg-white p-4 shadow-sm dark:border-slate-800 dark:bg-slate-900">
        <div className="flex items-center justify-between border-b border-slate-100 pb-2.5 dark:border-slate-800">
          <h3 className="flex items-center gap-1.5 text-xs font-semibold uppercase tracking-wider text-slate-500 dark:text-slate-400">
            <KeyRound className="h-3.5 w-3.5 text-emerald-600 dark:text-emerald-400" />
            <span>TMS Idempotency Ledger</span>
          </h3>
          <span className="text-[11px] text-slate-400">{idempotency_records.length}</span>
        </div>

        {idempotency_records.length === 0 ? (
          <p className="mt-3 text-xs text-slate-500 dark:text-slate-400">
            No TMS write-back has been attempted for this shipment yet.
          </p>
        ) : (
          <div className="mt-3 space-y-2">
            {idempotency_records.map((rec) => {
              const recMeta = getStatusMeta(rec.status);
              return (
                <div
                  key={rec.id}
                  className="rounded-lg border border-slate-200 bg-slate-50 p-2.5 text-[11px] dark:border-slate-800 dark:bg-slate-800/50"
                >
                  <div className="flex items-center justify-between gap-2">
                    <span className="font-semibold text-slate-900 dark:text-white">
                      {formatActionLabel(rec.action_type)}
                    </span>
                    <Badge tone={recMeta.tone}>
                      {rec.status}
                      {rec.execution_state && rec.execution_state !== "SUCCEEDED" ? ` · ${rec.execution_state}` : ""}
                      {rec.http_status ? ` · HTTP ${rec.http_status}` : ""}
                    </Badge>
                  </div>
                  <div className="mt-1 flex items-center justify-between text-[10px] text-slate-500 dark:text-slate-400">
                    <span className="font-mono">Key: {rec.idempotency_key.slice(0, 8)}...</span>
                    <span>Attempts: {rec.attempt_count}</span>
                  </div>
                </div>
              );
            })}
          </div>
        )}
      </div>
    </section>
  );
};
