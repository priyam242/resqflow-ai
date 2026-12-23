import React from "react";
import { Activity, Database, KeyRound, Lock, Radio, Server, ShieldAlert } from "lucide-react";
import type { OpsAuthStatus, RuntimeStatusResponse } from "../types";
import { Badge } from "../components/ui/Badge";

interface SystemHealthPageProps {
  authStatus: OpsAuthStatus | null;
  runtimeStatus: RuntimeStatusResponse | null;
  evalAvailable: boolean | null;
  scopeNotice: string;
}

export const SystemHealthPage: React.FC<SystemHealthPageProps> = ({
  authStatus,
  runtimeStatus,
  evalAvailable,
  scopeNotice,
}) => {
  const rows = [
    {
      name: "FastAPI Web Runtime",
      icon: Server,
      status: runtimeStatus ? "Connected" : "Unverified",
      tone: runtimeStatus ? ("emerald" as const) : ("amber" as const),
      detail: `Environment: ${runtimeStatus?.app_env || authStatus?.app_env || "unknown"}`,
    },
    {
      name: "Database Engine",
      icon: Database,
      status: runtimeStatus?.database_dialect ? "Connected" : "Unverified",
      tone: runtimeStatus?.database_dialect ? ("emerald" as const) : ("amber" as const),
      detail: `Active dialect: ${runtimeStatus?.database_dialect || "Unavailable"}`,
    },
    {
      name: "Gemini AI Configuration",
      icon: Activity,
      status: runtimeStatus?.gemini_configured ? "Configured (Unverified Live)" : "Unavailable",
      tone: runtimeStatus?.gemini_configured ? ("indigo" as const) : ("amber" as const),
      detail: runtimeStatus
        ? `Model: ${runtimeStatus.gemini_model} (source: ${runtimeStatus.gemini_model_source}). Configured status does not verify live Google API quota or billing.`
        : "Runtime status unavailable.",
    },
    {
      name: "Official TMS Integration",
      icon: KeyRound,
      status:
        runtimeStatus?.tms_configured && runtimeStatus?.tms_base_url_configured
          ? "Configured (Unverified Live)"
          : "Unavailable",
      tone:
        runtimeStatus?.tms_configured && runtimeStatus?.tms_base_url_configured
          ? ("indigo" as const)
          : ("amber" as const),
      detail: runtimeStatus?.tms_configured
        ? "Sandbox tenant credentials and base URL configured locally (live reachability verified only when an action executes)."
        : "Default tenant key unset; per-request judge keys remain supported when supplied.",
    },
    {
      name: "Offline Eval Summary Endpoint",
      icon: Lock,
      status: evalAvailable === null ? "Unverified" : evalAvailable ? "Available" : "Unavailable",
      tone:
        evalAvailable === null
          ? ("slate" as const)
          : evalAvailable
          ? ("indigo" as const)
          : ("amber" as const),
      detail:
        "Reflects /api/ops/eval-summary static report availability only; does not verify live AI, TMS, or automated judge endpoints.",
    },
    {
      name: "Background Maintenance Worker",
      icon: Radio,
      status: runtimeStatus?.background_worker_enabled ? "Connected" : "Disabled",
      tone: runtimeStatus?.background_worker_enabled ? ("emerald" as const) : ("slate" as const),
      detail: runtimeStatus?.background_worker_enabled
        ? "Single-worker polling & reminder loop active."
        : "Disabled by default; triggers on demand via Reminders or scheduled deploy.",
    },
    {
      name: "Inbound Webhook Receiver",
      icon: ShieldAlert,
      status: runtimeStatus?.webhook_enabled ? "Configured" : "Disabled",
      tone: runtimeStatus?.webhook_enabled ? ("amber" as const) : ("slate" as const),
      detail: "Kept disabled by default until external sender signature verification is supported.",
    },
  ];

  return (
    <div className="space-y-5">
      <section className="rounded-xl border border-slate-200 bg-white p-5 shadow-sm dark:border-slate-800 dark:bg-slate-900">
        <h2 className="text-sm font-semibold text-slate-900 dark:text-white">
          System Health & Integration Posture
        </h2>
        <p className="mt-1 text-xs text-slate-500 dark:text-slate-400">
          Distinguishes between verified local/database connections, configured credentials, and
          intentionally disabled subsystems. Secret values are never exposed.
        </p>

        <div className="mt-4 divide-y divide-slate-100 dark:divide-slate-800">
          {rows.map((item) => {
            const Icon = item.icon;
            return (
              <div
                key={item.name}
                className="flex flex-wrap items-center justify-between gap-3 py-3 first:pt-0 last:pb-0"
              >
                <div className="flex items-start gap-3">
                  <div className="mt-0.5 rounded-lg bg-slate-100 p-2 text-slate-700 dark:bg-slate-800 dark:text-slate-300">
                    <Icon className="h-4 w-4" />
                  </div>
                  <div>
                    <div className="text-xs font-semibold text-slate-900 dark:text-white">
                      {item.name}
                    </div>
                    <p className="mt-0.5 text-[11px] text-slate-500 dark:text-slate-400">
                      {item.detail}
                    </p>
                  </div>
                </div>
                <Badge tone={item.tone}>{item.status}</Badge>
              </div>
            );
          })}
        </div>
      </section>

      <section className="rounded-xl border border-slate-200 bg-white p-5 text-xs shadow-sm dark:border-slate-800 dark:bg-slate-900">
        <h3 className="font-semibold text-slate-900 dark:text-white">
          Access Scope & Authentication Notes
        </h3>
        <ul className="mt-2 space-y-1.5 leading-5 text-slate-600 dark:text-slate-300">
          <li>
            • <strong>Operator Scope:</strong> {scopeNotice} (all ingested tenants are visible to
            authenticated operations administrators).
          </li>
          <li>
            • <strong>Session Storage:</strong> Only non-sensitive theme preference is persisted in
            <code className="mx-1 font-mono">localStorage</code>; Basic credentials remain scoped
            to <code className="font-mono">sessionStorage</code> until sign out.
          </li>
          <li>
            • <strong>Basic Auth UX Note:</strong> Direct browser navigation to protected API URLs
            can trigger the browser-native Basic Auth prompt due to backend{" "}
            <code className="font-mono">WWW-Authenticate: Basic</code> headers; replacing Basic with
            HttpOnly cookie or bearer session tokens cleanly eliminates it in a future backend pass.
          </li>
        </ul>
      </section>
    </div>
  );
};
