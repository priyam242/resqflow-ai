import React, { useState } from "react";
import {
  AlertCircle,
  CheckCircle2,
  Eye,
  EyeOff,
  Languages,
  Lock,
  RefreshCw,
  ShieldCheck,
} from "lucide-react";
import type { ThemePreference } from "../hooks/useTheme";
import { BrandLockup } from "../components/ui/BrandLogo";

export type LoginAuthState =
  | "checking"
  | "signed_out"
  | "invalid_login"
  | "missing_config"
  | "server_error"
  | "authenticated";

interface LoginPageProps {
  authState: LoginAuthState;
  authDetail: string | null;
  username: string;
  password: string;
  submitting: boolean;
  onUsernameChange: (v: string) => void;
  onPasswordChange: (v: string) => void;
  onSubmit: (e: React.FormEvent) => void;
  onExploreDemo: () => void;
  onRetryCheck: () => void;
  retryCooldownSeconds?: number;
  themePreference: ThemePreference;
  onChangeTheme: (pref: ThemePreference) => void;
  scopeNotice: string;
}

export const LoginPage: React.FC<LoginPageProps> = ({
  authState,
  authDetail,
  username,
  password,
  submitting,
  onUsernameChange,
  onPasswordChange,
  onSubmit,
  onExploreDemo,
  onRetryCheck,
  scopeNotice,
  retryCooldownSeconds = 0,
}) => {
  const [showPassword, setShowPassword] = useState(false);

  return (
    <div className="min-h-screen w-full overflow-x-hidden bg-[#F8FAFC] text-[#0F172A] dark:bg-[#0B1120] dark:text-slate-100 lg:grid lg:grid-cols-12">
      {/* Left Brand & Capability Showcase */}
      <div className="relative flex flex-col justify-between bg-[#0F172A] p-6 text-white sm:p-10 lg:col-span-6 xl:col-span-7">
        <div className="flex items-center justify-between">
          <div className="flex items-center gap-2.5">
            <BrandLockup inverted subtitle="AI Delivery Recovery" />
          </div>
          <span className="rounded-full border border-slate-700 bg-slate-800/80 px-3 py-1 text-[11px] font-medium text-slate-300">
            Operations Portal
          </span>
        </div>

        <div className="my-8 max-w-xl space-y-6 lg:my-0">
          {/* Original Logistics Route Recovery SVG Illustration */}
          <svg
            viewBox="0 0 420 110"
            className="w-full max-w-md text-slate-400"
            fill="none"
            aria-hidden="true"
          >
            <rect
              x="2"
              y="14"
              width="416"
              height="82"
              rx="12"
              fill="#1E293B"
              stroke="#334155"
              strokeWidth="1.2"
            />
            <path
              d="M38 66C85 66 95 36 145 36C195 36 205 66 255 66C295 66 318 42 368 42"
              stroke="#6366F1"
              strokeWidth="2.5"
              strokeDasharray="5 4"
              strokeLinecap="round"
            />
            <circle cx="38" cy="66" r="7" fill="#334155" stroke="#94A3B8" strokeWidth="2" />
            <circle cx="145" cy="36" r="7" fill="#4F46E5" stroke="#C7D2FE" strokeWidth="2" />
            <circle cx="255" cy="66" r="7" fill="#4F46E5" stroke="#C7D2FE" strokeWidth="2" />
            <circle cx="372" cy="42" r="10" fill="#10B981" />
            <path
              d="M367.5 42L370.5 45L377 38.5"
              stroke="#FFFFFF"
              strokeWidth="2.2"
              strokeLinecap="round"
              strokeLinejoin="round"
            />
            <text x="26" y="84" fill="#94A3B8" fontSize="9" fontFamily="Inter, sans-serif">
              NDR Alert
            </text>
            <text x="118" y="23" fill="#CBD5E1" fontSize="9" fontFamily="Inter, sans-serif">
              Customer Confirm
            </text>
            <text x="228" y="84" fill="#CBD5E1" fontSize="9" fontFamily="Inter, sans-serif">
              Idempotent Sync
            </text>
            <text x="342" y="24" fill="#6EE7B7" fontSize="9" fontFamily="Inter, sans-serif">
              Action synced
            </text>
          </svg>

          <div>
            <h1 className="text-2xl font-semibold tracking-tight text-white sm:text-3xl">
              Recover failed cash-on-delivery shipments cleanly and safely.
            </h1>
            <p className="mt-3 text-sm leading-6 text-slate-300">
              Coordinate multilingual customer conversations, confirm reattempts and address updates,
              and escalate edge cases to human operators with deterministic safety controls.
            </p>
          </div>

          <div className="grid grid-cols-1 gap-3 sm:grid-cols-3">
            <div className="rounded-xl border border-slate-800 bg-slate-900/70 p-3.5">
              <Languages className="h-4 w-4 text-emerald-400" />
              <div className="mt-2 text-xs font-semibold text-white">
                Multilingual conversations
              </div>
              <p className="mt-1 text-[11px] leading-4 text-slate-400">
                English, Hindi, Hinglish, and Tamil customer resolution.
              </p>
            </div>
            <div className="rounded-xl border border-slate-800 bg-slate-900/70 p-3.5">
              <CheckCircle2 className="h-4 w-4 text-indigo-400" />
              <div className="mt-2 text-xs font-semibold text-white">
                Reliable TMS synchronization
              </div>
              <p className="mt-1 text-[11px] leading-4 text-slate-400">
                Consent-gated, idempotent writes with timeout reconciliation.
              </p>
            </div>
            <div className="rounded-xl border border-slate-800 bg-slate-900/70 p-3.5">
              <ShieldCheck className="h-4 w-4 text-emerald-400" />
              <div className="mt-2 text-xs font-semibold text-white">
                Human-controlled AI learning
              </div>
              <p className="mt-1 text-[11px] leading-4 text-slate-400">
                Operator review required before new cue patterns activate.
              </p>
            </div>
          </div>
        </div>

        <div className="text-[11px] text-slate-400">
          {scopeNotice} · Authenticated operator access only
        </div>
      </div>

      {/* Right Sign-In Panel */}
      <div className="flex items-center justify-center p-6 sm:p-10 lg:col-span-6 xl:col-span-5">
        <div className="w-full max-w-md rounded-2xl border border-slate-200 bg-white p-6 shadow-sm dark:border-slate-800 dark:bg-slate-900 sm:p-8">
          <div className="flex items-center gap-2 text-xs font-medium text-indigo-600 dark:text-indigo-400">
            <Lock className="h-3.5 w-3.5" />
            <span>Operator Authentication</span>
          </div>
          <h2 className="mt-2 text-xl font-semibold tracking-tight text-slate-900 dark:text-white">
            Welcome back
          </h2>
          <p className="mt-1 text-xs text-slate-500 dark:text-slate-400">
            Sign in to access active NDR queues, live conversations, and system controls.
          </p>

          {authState === "checking" && (
            <div className="mt-6 rounded-xl border border-slate-200 bg-slate-50 p-4 text-xs text-slate-600 dark:border-slate-800 dark:bg-slate-800/60 dark:text-slate-300">
              Checking service authentication status...
            </div>
          )}

          {authState === "missing_config" && (
            <div className="mt-6 space-y-3 rounded-xl border border-amber-200 bg-amber-50 p-4 dark:border-amber-900/60 dark:bg-amber-950/30">
              <div className="flex items-start gap-2">
                <AlertCircle className="mt-0.5 h-4 w-4 shrink-0 text-amber-700 dark:text-amber-400" />
                <div>
                  <div className="text-xs font-semibold text-amber-900 dark:text-amber-200">
                    Operations Authentication Not Configured
                  </div>
                  <p className="mt-1 text-[11px] leading-4 text-amber-800 dark:text-amber-300">
                    {authDetail ||
                      "Server operator credentials are not configured yet. Set operator credentials on the backend host before signing in."}
                  </p>
                </div>
              </div>
              <button
                type="button"
                onClick={onRetryCheck}
                className="inline-flex items-center gap-1.5 rounded-lg border border-amber-300 bg-white px-3 py-1.5 text-xs font-medium text-amber-900 hover:bg-amber-100 dark:border-amber-800 dark:bg-slate-900 dark:text-amber-200"
              >
                <RefreshCw className="h-3.5 w-3.5" />
                Retry Status Check
              </button>
            </div>
          )}

          {(authState === "signed_out" || authState === "invalid_login") && (
            <form onSubmit={onSubmit} className="mt-6 space-y-4">
              {authState === "invalid_login" && (
                <div
                  role="alert"
                  className="flex items-start gap-2 rounded-lg border border-red-200 bg-red-50 px-3 py-2.5 text-xs text-red-700 dark:border-red-900/60 dark:bg-red-950/40 dark:text-red-300"
                >
                  <AlertCircle className="mt-0.5 h-4 w-4 shrink-0" />
                  <span>{authDetail || "Invalid username or password."}</span>
                </div>
              )}

              <div>
                <label
                  htmlFor="login-username"
                  className="block text-xs font-medium text-slate-700 dark:text-slate-300"
                >
                  Username
                </label>
                <input
                  id="login-username"
                  type="text"
                  autoComplete="username"
                  required
                  value={username}
                  onChange={(e) => onUsernameChange(e.target.value)}
                  placeholder="Enter operator username"
                  className="mt-1.5 w-full rounded-lg border border-slate-200 bg-white px-3 py-2 text-sm text-slate-900 placeholder:text-slate-400 focus:border-indigo-500 focus:outline-none focus:ring-2 focus:ring-indigo-500/20 dark:border-slate-700 dark:bg-slate-800 dark:text-white"
                />
              </div>

              <div>
                <label
                  htmlFor="login-password"
                  className="block text-xs font-medium text-slate-700 dark:text-slate-300"
                >
                  Password
                </label>
                <div className="relative mt-1.5">
                  <input
                    id="login-password"
                    type={showPassword ? "text" : "password"}
                    autoComplete="current-password"
                    required
                    value={password}
                    onChange={(e) => onPasswordChange(e.target.value)}
                    placeholder="Enter operator password"
                    className="w-full rounded-lg border border-slate-200 bg-white py-2 pl-3 pr-10 text-sm text-slate-900 placeholder:text-slate-400 focus:border-indigo-500 focus:outline-none focus:ring-2 focus:ring-indigo-500/20 dark:border-slate-700 dark:bg-slate-800 dark:text-white"
                  />
                  <button
                    type="button"
                    onClick={() => setShowPassword((prev) => !prev)}
                    aria-label={showPassword ? "Hide password" : "Show password"}
                    className="absolute inset-y-0 right-0 flex items-center px-3 text-slate-400 hover:text-slate-600 dark:hover:text-slate-200"
                  >
                    {showPassword ? (
                      <EyeOff className="h-4 w-4" />
                    ) : (
                      <Eye className="h-4 w-4" />
                    )}
                  </button>
                </div>
              </div>

              <button
                type="submit"
                disabled={submitting}
                className="flex w-full items-center justify-center gap-2 rounded-lg bg-[#0F172A] px-4 py-2.5 text-sm font-semibold text-white transition hover:bg-slate-800 disabled:opacity-50 dark:bg-indigo-600 dark:hover:bg-indigo-500"
              >
                {submitting && <RefreshCw className="h-4 w-4 animate-spin" />}
                <span>{submitting ? "Signing in..." : "Sign In"}</span>
              </button>
            </form>
          )}

          {/* Safe Isolated Judge Demo Entry */}
          <div className="mt-5 border-t border-slate-200 pt-4 dark:border-slate-800">
            <button
              type="button"
              onClick={onExploreDemo}
              className="flex w-full items-center justify-center gap-2 rounded-lg border border-indigo-300 bg-indigo-50 px-4 py-2.5 text-sm font-semibold text-indigo-800 transition hover:bg-indigo-100 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-indigo-500 dark:border-indigo-700 dark:bg-indigo-950/50 dark:text-indigo-200 dark:hover:bg-indigo-950/80"
            >
              <span>Explore Demo</span>
            </button>
            <p className="mt-2 text-center text-[11px] leading-4 text-slate-600 dark:text-slate-300">
              Explore a safe interactive demo with sample shipments. No credentials required.
            </p>
          </div>

          {authState === "server_error" && (
            <div className="mt-6 space-y-3 rounded-xl border border-red-200 bg-red-50 p-4 text-xs text-red-800 dark:border-red-900/60 dark:bg-red-950/30 dark:text-red-200">
              <div className="font-semibold">
                {retryCooldownSeconds > 0
                  ? "Service temporarily busy. Please retry shortly."
                  : "Unable to reach operations API"}
              </div>
              <p>
                {retryCooldownSeconds > 0
                  ? `Operations API rate-limit active. Retry available in ${retryCooldownSeconds}s, or open Explore Demo above.`
                  : authDetail || "Please verify backend availability and retry."}
              </p>
              <button
                type="button"
                disabled={retryCooldownSeconds > 0}
                onClick={onRetryCheck}
                className="inline-flex items-center gap-1.5 rounded-lg border border-red-300 bg-white px-3 py-1.5 font-medium text-red-800 hover:bg-red-100 disabled:cursor-not-allowed disabled:opacity-60 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-red-500 dark:border-red-800 dark:bg-slate-900 dark:text-red-200"
              >
                <RefreshCw className="h-3.5 w-3.5" />
                {retryCooldownSeconds > 0
                  ? `Retry Connection (${retryCooldownSeconds}s)`
                  : "Retry Connection"}
              </button>
            </div>
          )}
        </div>
      </div>
    </div>
  );
};
