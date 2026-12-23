import { useCallback, useEffect, useRef, useState } from "react";
import {
  Activity,
  BarChart3,
  BookOpenCheck,
  CheckCircle2,
  Clock,
  IndianRupee,
  MessageSquare,
  PhoneCall,
  RefreshCw,
  Send,
  ShieldAlert,
  SlidersHorizontal,
  Sparkles,
  UserCheck,
  XCircle,
} from "lucide-react";
import {
  api,
  ApiError,
  clearOpsCredentials,
  hasOpsCredentials,
  setOpsCredentials,
} from "./api";
import type {
  BrandPolicy,
  ConversationDetail,
  ConversationSummary,
  EvalSummaryResponse,
  OpsMetrics,
  PatternListResponse,
  RuntimeStatusResponse,
  VoiceCallResult,
} from "./types";

type AuthState =
  | "checking"
  | "missing_config"
  | "signed_out"
  | "invalid_login"
  | "server_error"
  | "authenticated";

function getIstDatePlusDays(days: number): string {
  const now = new Date();
  const ist = new Date(now.getTime() + 5.5 * 60 * 60 * 1000);
  ist.setUTCDate(ist.getUTCDate() + days);
  return ist.toISOString().slice(0, 10);
}

const DEFAULT_CUE_TAGS = [
  "ask_address_change",
  "ask_cancel_or_return",
  "ask_dispatch",
  "ask_hold",
  "ask_later_try",
  "ask_online_payment",
  "ask_reschedule",
  "call_me_later",
  "cash_not_ready",
  "day_day_after",
  "day_today",
  "day_tomorrow",
  "day_weekend",
  "family_member_ref",
  "out_of_home",
  "time_afternoon",
  "time_after_sunset",
  "time_after_work",
  "time_evening",
  "time_morning",
  "unavailable_now",
  "will_be_available",
];

type ActiveTab = "ops" | "patterns" | "brands" | "eval";

const TEST_CHIPS: Array<{ label: string; text: string }> = [
  { label: "Hindi Reattempt", text: "हाँ चाहिए, परसों शाम में आ जाइए।" },
  { label: "Confirm (HI)", text: "हाँ, सही है" },
  {
    label: "Hinglish 5-Digit Pin",
    text: "Address galat hai. Plot 9, MG Road, Mandir ke paas, pincode 41102",
  },
  { label: "Fix Pin 411021", text: "Sorry, 411021 hai" },
  { label: "Confirm (Hinglish)", text: "Haan sahi hai" },
  { label: "Tamil Prepaid", text: "பணம் இல்லை. ஆன்லைனில் செலுத்தலாமா?" },
  { label: "Ask Discount", text: "Discount do toh le lunga" },
  { label: "STOP Opt-Out", text: "STOP" },
];

function gateBadge(source: string | null) {
  switch (source) {
    case "rule":
      return (
        <span className="inline-flex items-center rounded-full bg-emerald-50 px-2 py-0.5 text-[11px] font-medium text-emerald-700 ring-1 ring-emerald-200">
          Gate 1: Python Rule · ₹0
        </span>
      );
    case "approved_pattern":
      return (
        <span className="inline-flex items-center rounded-full bg-sky-50 px-2 py-0.5 text-[11px] font-medium text-sky-700 ring-1 ring-sky-200">
          Gate 2: Pattern KB · ₹0
        </span>
      );
    case "llm":
      return (
        <span className="inline-flex items-center rounded-full bg-amber-50 px-2 py-0.5 text-[11px] font-medium text-amber-800 ring-1 ring-amber-200">
          Gate 3: Gemini AI
        </span>
      );
    case "human":
      return (
        <span className="inline-flex items-center rounded-full bg-indigo-50 px-2 py-0.5 text-[11px] font-medium text-indigo-700 ring-1 ring-indigo-200">
          Human Ops
        </span>
      );
    default:
      return (
        <span className="inline-flex items-center rounded-full bg-slate-100 px-2 py-0.5 text-[11px] font-medium text-slate-600 ring-1 ring-slate-200">
          Template · ₹0
        </span>
      );
  }
}

function outcomeBadge(outcome: string | null, state: string, optedOut: boolean) {
  if (optedOut || outcome === "opt_out") {
    return (
      <span className="rounded-full bg-rose-50 px-2 py-0.5 text-[11px] font-semibold text-rose-700 ring-1 ring-rose-200">
        OPTED OUT
      </span>
    );
  }
  if (outcome === "reattempt" || outcome === "address_update" || outcome === "prepaid") {
    return (
      <span className="rounded-full bg-emerald-50 px-2 py-0.5 text-[11px] font-semibold text-emerald-700 ring-1 ring-emerald-200">
        {outcome.toUpperCase()}
      </span>
    );
  }
  if (outcome === "rto" || outcome === "close_politely") {
    return (
      <span className="rounded-full bg-amber-50 px-2 py-0.5 text-[11px] font-semibold text-amber-800 ring-1 ring-amber-200">
        {outcome.toUpperCase()}
      </span>
    );
  }
  return (
    <span className="rounded-full bg-slate-100 px-2 py-0.5 text-[11px] font-medium text-slate-700 ring-1 ring-slate-200">
      {state}
    </span>
  );
}

export default function App() {
  const [tab, setTab] = useState<ActiveTab>("ops");
  const [metrics, setMetrics] = useState<OpsMetrics | null>(null);
  const [conversations, setConversations] = useState<ConversationSummary[]>([]);
  const [selectedId, setSelectedId] = useState<string | null>(null);
  const [detail, setDetail] = useState<ConversationDetail | null>(null);

  const [search, setSearch] = useState("");
  const [statusFilter, setStatusFilter] = useState("");
  const [reasonFilter, setReasonFilter] = useState("");
  const [langFilter, setLangFilter] = useState("");
  const [modeFilter, setModeFilter] = useState("");

  const [customerInput, setCustomerInput] = useState("");
  const [opsInput, setOpsInput] = useState("");
  const [opsAction, setOpsAction] = useState("");
  const [opsReattemptDate, setOpsReattemptDate] = useState(() => getIstDatePlusDays(1));
  const [opsReattemptSlot, setOpsReattemptSlot] = useState<"morning" | "afternoon" | "evening">(
    "morning"
  );
  const [opsAddrLine1, setOpsAddrLine1] = useState("");
  const [opsAddrLandmark, setOpsAddrLandmark] = useState("");
  const [opsAddrCity, setOpsAddrCity] = useState("");
  const [opsAddrPincode, setOpsAddrPincode] = useState("");
  const [opsConfirmPending, setOpsConfirmPending] = useState(false);
  const [voicePreview, setVoicePreview] = useState<VoiceCallResult | null>(null);
  const [autoBootstrapping, setAutoBootstrapping] = useState(false);
  const autoBootstrappedRef = useRef(false);

  const [patterns, setPatterns] = useState<PatternListResponse>({
    approved: [],
    candidates: [],
    available_cue_tags: DEFAULT_CUE_TAGS,
  });
  const [primaryCue, setPrimaryCue] = useState("ask_dispatch");
  const [secondaryCue, setSecondaryCue] = useState("time_after_sunset");
  const [newPatternLang, setNewPatternLang] = useState("en");
  const [newPatternIntent, setNewPatternIntent] = useState<"reattempt" | "prepaid" | "rto">(
    "reattempt"
  );
  const [newPatternDayOffset, setNewPatternDayOffset] = useState<number>(1);
  const [newPatternSlot, setNewPatternSlot] = useState<"morning" | "afternoon" | "evening">(
    "evening"
  );
  const [newPatternRtoReason, setNewPatternRtoReason] = useState("customer_requested_return");

  const [brands, setBrands] = useState<BrandPolicy[]>([]);
  const [brandName, setBrandName] = useState("UrbanCraft");
  const [brandTone, setBrandTone] = useState("helpful_concise");
  const [brandActions, setBrandActions] = useState("reattempt,address_update,prepaid,rto");
  const [brandLangs, setBrandLangs] = useState("en,hi,hinglish,ta");

  const [evalSummary, setEvalSummary] = useState<EvalSummaryResponse | null>(null);
  const [evalError, setEvalError] = useState<string | null>(null);
  const [runtimeStatus, setRuntimeStatus] = useState<RuntimeStatusResponse | null>(null);
  const [busy, setBusy] = useState(false);
  const [banner, setBanner] = useState<string | null>(null);
  const [errorMsg, setErrorMsg] = useState<string | null>(null);
  const [authState, setAuthState] = useState<AuthState>("checking");
  const [authDetail, setAuthDetail] = useState<string | null>(null);
  const [opsSignedIn, setOpsSignedIn] = useState(() => hasOpsCredentials());
  const [loginUser, setLoginUser] = useState("");
  const [loginPass, setLoginPass] = useState("");

  const loadOpsData = useCallback(
    async (fromLoginSubmit = false) => {
      try {
        const authStatus = await api.getOpsAuthStatus();
        if (!authStatus.ops_auth_configured) {
          clearOpsCredentials();
          setOpsSignedIn(false);
          setAuthState("missing_config");
          setAuthDetail(
            "OPS_USERNAME and OPS_PASSWORD are not set in the server environment (.env or Render)."
          );
          return;
        }
        if (!hasOpsCredentials()) {
          setOpsSignedIn(false);
          setAuthState("signed_out");
          setAuthDetail(null);
          return;
        }

        const [m, list, rt] = await Promise.all([
          api.getMetrics(),
          api.listConversations({
            search,
            status: statusFilter,
            reason_code: reasonFilter,
            language: langFilter,
            assigned_mode: modeFilter,
          }),
          api.getRuntimeStatus(),
        ]);

        setAuthState("authenticated");
        setAuthDetail(null);
        setOpsSignedIn(true);
        setRuntimeStatus(rt);

        const noFiltersActive =
          !search && !statusFilter && !reasonFilter && !langFilter && !modeFilter;
        if (list.length === 0 && noFiltersActive && !autoBootstrappedRef.current) {
          autoBootstrappedRef.current = true;
          if (!rt.tms_base_url_configured) {
            setBanner(
              "Connected to database cleanly (0 conversations). Configure TMS_BASE_URL to bootstrap sandbox NDRs."
            );
          } else {
            setAutoBootstrapping(true);
            try {
              const boot = await api.bootstrapSandbox();
              const [mAfter, listAfter] = await Promise.all([
                api.getMetrics(),
                api.listConversations({}),
              ]);
              setMetrics(mAfter);
              setConversations(listAfter);
              setSelectedId(listAfter.length > 0 ? listAfter[0].id : null);
              setBanner(
                `Connected to Live TMS Sandbox & ingested ${boot.fetched_ndrs} active NDRs (Tenant ${boot.tenant_key_masked}).`
              );
              return;
            } catch (bootErr) {
              setErrorMsg(
                bootErr instanceof Error
                  ? `Sandbox bootstrap skipped: ${bootErr.message}`
                  : "Sandbox bootstrap skipped."
              );
            } finally {
              setAutoBootstrapping(false);
            }
          }
        }

        setMetrics(m);
        setConversations(list);
        setSelectedId((prev) => {
          if (prev && list.some((c) => c.id === prev)) return prev;
          return list.length > 0 ? list[0].id : null;
        });
      } catch (err) {
        if (err instanceof ApiError && err.status === 401) {
          clearOpsCredentials();
          setOpsSignedIn(false);
          setAuthState(fromLoginSubmit ? "invalid_login" : "signed_out");
          setAuthDetail(
            fromLoginSubmit
              ? "Invalid operations username or password."
              : "Please sign in with valid operations credentials."
          );
          return;
        }
        if (err instanceof ApiError && err.status === 503) {
          clearOpsCredentials();
          setOpsSignedIn(false);
          setAuthState("missing_config");
          setAuthDetail(err.message);
          return;
        }
        setAuthState("server_error");
        setAuthDetail(err instanceof Error ? err.message : "Failed to load console data.");
      }
    },
    [search, statusFilter, reasonFilter, langFilter, modeFilter]
  );

  const loadDetail = useCallback(async (id: string | null) => {
    if (!id) {
      setDetail(null);
      return;
    }
    try {
      const d = await api.getConversation(id);
      setDetail(d);
    } catch (err) {
      setErrorMsg(err instanceof Error ? err.message : "Failed to load conversation.");
    }
  }, []);

  useEffect(() => {
    void loadOpsData(false);
  }, [loadOpsData]);

  useEffect(() => {
    if (authState !== "authenticated") {
      setDetail(null);
      return;
    }
    void loadDetail(selectedId);
    setVoicePreview(null);
    setOpsAction("");
    setOpsConfirmPending(false);
  }, [selectedId, authState, loadDetail]);

  useEffect(() => {
    if (authState !== "authenticated") return;
    if (tab === "patterns") {
      void api.listPatterns().then(setPatterns).catch((e) => setErrorMsg(String(e)));
    } else if (tab === "brands") {
      void api.listBrands().then(setBrands).catch((e) => setErrorMsg(String(e)));
    } else if (tab === "eval") {
      setEvalError(null);
      void api
        .getEvalSummary()
        .then((res) => {
          setEvalSummary(res);
          setEvalError(null);
        })
        .catch((e) => {
          setEvalSummary(null);
          setEvalError(e instanceof Error ? e.message : "Failed to fetch evaluation summary.");
        });
    }
  }, [tab, authState]);

  const handleBootstrap = async () => {
    setBusy(true);
    setErrorMsg(null);
    try {
      const res = await api.bootstrapSandbox();
      setBanner(
        `Bootstrapped ${res.fetched_ndrs} live TMS sandbox NDRs (Tenant ${res.tenant_key_masked}).`
      );
      await loadOpsData();
    } catch (err) {
      setErrorMsg(err instanceof Error ? err.message : "Sandbox bootstrap failed.");
    } finally {
      setBusy(false);
    }
  };

  const handleRunReminders = async () => {
    setBusy(true);
    setErrorMsg(null);
    try {
      const res = await api.runReminders();
      setBanner(`Reminder check: ${res.reminded} reminded, ${res.escalated} escalated to Human Ops.`);
      await loadOpsData();
      if (selectedId) await loadDetail(selectedId);
    } catch (err) {
      setErrorMsg(err instanceof Error ? err.message : "Reminder check failed.");
    } finally {
      setBusy(false);
    }
  };

  const handleCustomerReply = async (textToSend?: string) => {
    const payloadText = (textToSend ?? customerInput).trim();
    if (!selectedId || !payloadText) return;
    setBusy(true);
    setErrorMsg(null);
    try {
      await api.simulateCustomerReply(selectedId, payloadText);
      if (!textToSend) setCustomerInput("");
      await Promise.all([loadOpsData(), loadDetail(selectedId)]);
    } catch (err) {
      setErrorMsg(err instanceof Error ? err.message : "Failed to process reply.");
    } finally {
      setBusy(false);
    }
  };

  const handleTakeoverToggle = async () => {
    if (!detail) return;
    setBusy(true);
    setErrorMsg(null);
    try {
      if (detail.conversation.assigned_mode === "human") {
        await api.release(detail.conversation.id);
      } else {
        await api.takeover(detail.conversation.id);
      }
      await Promise.all([loadOpsData(), loadDetail(detail.conversation.id)]);
    } catch (err) {
      setErrorMsg(err instanceof Error ? err.message : "Takeover update failed.");
    } finally {
      setBusy(false);
    }
  };

  const validateManualActionInputs = (): string | null => {
    if (opsAction === "reattempt") {
      if (!/^\d{4}-\d{2}-\d{2}$/.test(opsReattemptDate)) {
        return "Reattempt date must be YYYY-MM-DD (IST).";
      }
    } else if (opsAction === "address_update") {
      if (
        !opsAddrLine1.trim() ||
        !opsAddrLandmark.trim() ||
        !opsAddrCity.trim() ||
        !/^\d{6}$/.test(opsAddrPincode.trim())
      ) {
        return "Address update requires line1, landmark, city, and a valid 6-digit pincode.";
      }
    }
    return null;
  };

  const handleSendOpsMessage = async (confirmed = false) => {
    if (!detail || busy) return;
    if (opsAction && detail.shipment.opted_out) {
      setErrorMsg("Customer opted out (STOP). Manual recovery TMS writes are blocked.");
      return;
    }
    if (!opsInput.trim() && !opsAction) return;

    if (opsAction) {
      const validationErr = validateManualActionInputs();
      if (validationErr) {
        setErrorMsg(validationErr);
        return;
      }
      if (!confirmed) {
        setErrorMsg(null);
        setOpsConfirmPending(true);
        return;
      }
    }

    const messageText = opsInput.trim() || `Operator executed manual ${opsAction}`;
    setBusy(true);
    setErrorMsg(null);
    try {
      let payload: Record<string, unknown> = {};
      if (opsAction === "reattempt") {
        payload = {
          date: opsReattemptDate,
          slot: opsReattemptSlot,
          note: messageText,
        };
      } else if (opsAction === "address_update") {
        payload = {
          line1: opsAddrLine1.trim(),
          landmark: opsAddrLandmark.trim(),
          city: opsAddrCity.trim(),
          pincode: opsAddrPincode.trim(),
        };
      } else if (opsAction === "prepaid") {
        payload = { mode: "prepaid" };
      } else if (opsAction === "rto") {
        payload = { reason: "ops_confirmed_rto" };
      }

      await api.sendOperatorMessage(detail.conversation.id, messageText, opsAction, payload);
      setOpsInput("");
      setOpsAction("");
      setOpsConfirmPending(false);
      setOpsAddrLine1("");
      setOpsAddrLandmark("");
      setOpsAddrCity("");
      setOpsAddrPincode("");
      await Promise.all([loadOpsData(), loadDetail(detail.conversation.id)]);
    } catch (err) {
      setErrorMsg(err instanceof Error ? err.message : "Operator message failed.");
    } finally {
      setBusy(false);
    }
  };

  const handleVoiceCall = async () => {
    if (!detail) return;
    setBusy(true);
    setErrorMsg(null);
    try {
      const res = await api.triggerVoiceCall(detail.conversation.id);
      setVoicePreview(res);
      if ("speechSynthesis" in window) {
        window.speechSynthesis.cancel();
        const utter = new SpeechSynthesisUtterance(res.ivr_script);
        utter.lang = res.language === "hi" ? "hi-IN" : res.language === "ta" ? "ta-IN" : "en-IN";
        window.speechSynthesis.speak(utter);
      }
      await loadDetail(detail.conversation.id);
    } catch (err) {
      setErrorMsg(err instanceof Error ? err.message : "Voice fallback failed.");
    } finally {
      setBusy(false);
    }
  };

  const handleAddPattern = async () => {
    const cueTags = Array.from(new Set([primaryCue, secondaryCue].filter(Boolean)));
    if (cueTags.length === 0) return;
    setBusy(true);
    try {
      await api.createPattern({
        cue_tags: cueTags,
        language: newPatternLang,
        intent: newPatternIntent,
        ...(newPatternIntent === "reattempt"
          ? { day_offset: newPatternDayOffset, slot: newPatternSlot }
          : {}),
        ...(newPatternIntent === "rto" ? { rto_reason: newPatternRtoReason } : {}),
      });
      setPatterns(await api.listPatterns());
    } catch (err) {
      setErrorMsg(err instanceof Error ? err.message : "Pattern add failed.");
    } finally {
      setBusy(false);
    }
  };

  const handleSaveBrand = async () => {
    if (!brandName.trim()) return;
    setBusy(true);
    try {
      await api.saveBrand(brandName.trim(), {
        tone: brandTone.trim(),
        allowed_actions: brandActions
          .split(",")
          .map((s) => s.trim())
          .filter(Boolean),
        languages: brandLangs
          .split(",")
          .map((s) => s.trim())
          .filter(Boolean),
      });
      setBrands(await api.listBrands());
      setBanner(`Saved BrandConfig for ${brandName.trim()}.`);
    } catch (err) {
      setErrorMsg(err instanceof Error ? err.message : "Brand save failed.");
    } finally {
      setBusy(false);
    }
  };

  return (
    <div
      className={`min-h-screen bg-slate-50 text-slate-900 ${
        tab === "ops" && authState === "authenticated"
          ? "lg:flex lg:h-screen lg:flex-col lg:overflow-hidden"
          : ""
      }`}
    >
      {/* Top Navigation Header */}
      <header className="shrink-0 border-b border-slate-200 bg-white">
        <div className="mx-auto flex max-w-[1440px] flex-wrap items-center justify-between gap-3 px-4 py-2.5">
          <div className="flex items-center gap-3">
            <div className="flex h-9 w-9 items-center justify-center rounded-lg bg-slate-900 text-sm font-bold text-white">
              RQ
            </div>
            <div>
              <h1 className="text-base font-semibold tracking-tight text-slate-900">
                ResQFlow AI — Global-Admin Operations Console
              </h1>
              <p className="text-xs text-slate-500">
                Global-Admin View (Not Per-Tenant Isolated) · 3-Gate Adaptive Pipeline · Idempotent TMS Sync
              </p>
            </div>
          </div>

          <div className="flex items-center gap-2">
            {authState === "authenticated" && (
              <>
                {runtimeStatus && (
                  <span
                    title={`Model source: ${runtimeStatus.gemini_model_source}`}
                    className="hidden rounded-md border border-slate-200 bg-slate-50 px-2 py-1 text-[11px] font-medium text-slate-600 xl:inline-flex"
                  >
                    Gemini: {runtimeStatus.gemini_configured ? runtimeStatus.gemini_model : "Unconfigured"} · DB:{" "}
                    {runtimeStatus.database_dialect}
                  </span>
                )}
                <nav className="flex items-center gap-1 rounded-lg bg-slate-100 p-1">
                  {(
                    [
                      ["ops", "Live Ops & Rescue", MessageSquare],
                      ["patterns", "Adaptive Pattern KB", BookOpenCheck],
                      ["brands", "Brand Policies", SlidersHorizontal],
                      ["eval", "300-Conv Eval & Architecture", BarChart3],
                    ] as const
                  ).map(([key, label, Icon]) => (
                    <button
                      key={key}
                      onClick={() => setTab(key)}
                      className={`flex items-center gap-1.5 rounded-md px-3 py-1.5 text-xs font-medium transition ${
                        tab === key
                          ? "bg-white text-slate-900 shadow-sm"
                          : "text-slate-600 hover:text-slate-900"
                      }`}
                    >
                      <Icon className="h-3.5 w-3.5" />
                      {label}
                    </button>
                  ))}
                </nav>
              </>
            )}
            {opsSignedIn && authState === "authenticated" && (
              <button
                onClick={() => {
                  clearOpsCredentials();
                  setOpsSignedIn(false);
                  setAuthState("signed_out");
                  setAuthDetail(null);
                  setMetrics(null);
                  setConversations([]);
                  setSelectedId(null);
                  setDetail(null);
                  setPatterns({
                    approved: [],
                    candidates: [],
                    available_cue_tags: DEFAULT_CUE_TAGS,
                  });
                  setBrands([]);
                  setEvalSummary(null);
                  setEvalError(null);
                  setRuntimeStatus(null);
                  setBanner(null);
                  setErrorMsg(null);
                  setOpsAction("");
                  setOpsConfirmPending(false);
                  void loadOpsData(false);
                }}
                className="rounded-md border border-slate-200 px-2.5 py-1.5 text-xs font-medium text-slate-600 hover:bg-slate-50"
              >
                Sign Out
              </button>
            )}
          </div>
        </div>
      </header>

      <main
        className={`mx-auto w-full max-w-[1440px] px-4 py-3 ${
          tab === "ops" && authState === "authenticated"
            ? "lg:flex lg:min-h-0 lg:flex-1 lg:flex-col"
            : ""
        }`}
      >
        {authState !== "authenticated" ? (
          <div className="mx-auto mt-10 max-w-lg rounded-2xl border border-slate-200 bg-white p-6 shadow-sm">
            {authState === "checking" && (
              <div className="text-xs text-slate-600">
                Checking operations console authentication status...
              </div>
            )}

            {authState === "missing_config" && (
              <div className="space-y-3">
                <h2 className="text-base font-semibold text-slate-900">
                  Operations Authentication Not Configured
                </h2>
                <p className="text-xs leading-relaxed text-slate-600">
                  {authDetail ||
                    "Server-side OPS_USERNAME and OPS_PASSWORD environment variables are not set."}
                </p>
                <div className="rounded-lg border border-amber-200 bg-amber-50 p-3 text-xs text-amber-900">
                  <div className="font-semibold">Local / Render Setup</div>
                  <p className="mt-1">
                    Run <code className="font-mono">python scripts/init_local_env.py</code> locally
                    (or configure <code className="font-mono">OPS_USERNAME</code> and{" "}
                    <code className="font-mono">OPS_PASSWORD</code> in Render environment settings),
                    then restart the backend and click Retry.
                  </p>
                </div>
                <button
                  onClick={() => void loadOpsData(false)}
                  className="rounded-lg bg-slate-900 px-3.5 py-2 text-xs font-semibold text-white hover:bg-slate-800"
                >
                  Retry Status Check
                </button>
              </div>
            )}

            {(authState === "signed_out" || authState === "invalid_login") && (
              <form
                onSubmit={async (e) => {
                  e.preventDefault();
                  if (!loginUser.trim() || !loginPass) return;
                  setOpsCredentials(loginUser.trim(), loginPass);
                  setOpsSignedIn(true);
                  setLoginPass("");
                  setErrorMsg(null);
                  await loadOpsData(true);
                }}
                className="space-y-3.5"
              >
                <div>
                  <h2 className="text-base font-semibold text-slate-900">
                    Global-Admin Operations Sign-In
                  </h2>
                  <p className="mt-0.5 text-xs text-slate-500">
                    Sign in with HTTP Basic credentials configured for this ResQFlow AI server.
                  </p>
                </div>
                {authState === "invalid_login" && authDetail && (
                  <div className="rounded-lg border border-rose-200 bg-rose-50 px-3 py-2 text-xs text-rose-800">
                    {authDetail}
                  </div>
                )}
                <div className="space-y-2.5">
                  <div>
                    <label className="block text-xs font-medium text-slate-700">
                      Operations Username
                    </label>
                    <input
                      type="text"
                      placeholder="OPS_USERNAME"
                      value={loginUser}
                      onChange={(e) => setLoginUser(e.target.value)}
                      className="mt-1 w-full rounded-lg border border-slate-300 px-3 py-2 text-xs focus:border-slate-500 focus:outline-none"
                    />
                  </div>
                  <div>
                    <label className="block text-xs font-medium text-slate-700">
                      Operations Password
                    </label>
                    <input
                      type="password"
                      placeholder="OPS_PASSWORD"
                      value={loginPass}
                      onChange={(e) => setLoginPass(e.target.value)}
                      className="mt-1 w-full rounded-lg border border-slate-300 px-3 py-2 text-xs focus:border-slate-500 focus:outline-none"
                    />
                  </div>
                </div>
                <button
                  type="submit"
                  className="w-full rounded-lg bg-slate-900 px-4 py-2 text-xs font-semibold text-white hover:bg-slate-800"
                >
                  Sign In to Operations Console
                </button>
              </form>
            )}

            {authState === "server_error" && (
              <div className="space-y-3">
                <h2 className="text-base font-semibold text-rose-800">
                  Operations Server Connection Error
                </h2>
                <p className="text-xs text-slate-600">
                  {authDetail || "Unable to verify operations status with the backend."}
                </p>
                <button
                  onClick={() => void loadOpsData(false)}
                  className="rounded-lg bg-slate-900 px-3.5 py-2 text-xs font-semibold text-white hover:bg-slate-800"
                >
                  Retry Connection
                </button>
              </div>
            )}
          </div>
        ) : (
          <>
        {banner && (
          <div className="mb-2.5 flex shrink-0 items-center justify-between rounded-lg border border-emerald-200 bg-emerald-50 px-3 py-1.5 text-xs text-emerald-800">
            <span>{banner}</span>
            <button onClick={() => setBanner(null)} className="font-semibold hover:underline">
              Dismiss
            </button>
          </div>
        )}
        {errorMsg && (
          <div className="mb-2.5 flex shrink-0 items-center justify-between rounded-lg border border-rose-200 bg-rose-50 px-3 py-1.5 text-xs text-rose-800">
            <span>{errorMsg}</span>
            <button onClick={() => setErrorMsg(null)} className="font-semibold hover:underline">
              Dismiss
            </button>
          </div>
        )}

        {/* TAB 1: LIVE OPS & WHATSAPP RESCUE */}
        {tab === "ops" && (
          <>
            {/* Compact KPI Bar */}
            <section className="mb-3 grid shrink-0 grid-cols-2 gap-2.5 md:grid-cols-5">
              <div className="rounded-xl border border-slate-200 bg-white p-2.5">
                <div className="flex items-center justify-between text-[11px] text-slate-500">
                  <span>Contacted / Total</span>
                  <Activity className="h-3.5 w-3.5 text-slate-400" />
                </div>
                <div className="mt-0.5 text-lg font-bold text-slate-900">
                  {metrics?.contacted_count ?? 0} / {metrics?.total_shipments ?? 0}
                </div>
                <div className="text-[11px] text-slate-500">
                  Contact rate:{" "}
                  {metrics?.contact_rate_pct !== null && metrics?.contact_rate_pct !== undefined
                    ? `${metrics.contact_rate_pct}%`
                    : "N/A"}
                </div>
              </div>

              <div className="rounded-xl border border-slate-200 bg-white p-2.5">
                <div className="flex items-center justify-between text-[11px] text-slate-500">
                  <span>Actioned / Scheduled</span>
                  <CheckCircle2 className="h-3.5 w-3.5 text-emerald-600" />
                </div>
                <div className="mt-0.5 text-lg font-bold text-emerald-700">
                  {metrics?.actioned_pct !== null && metrics?.actioned_pct !== undefined
                    ? `${metrics.actioned_pct}%`
                    : "N/A"}
                </div>
                <div className="text-[11px] text-slate-500">
                  {metrics?.actioned_count ?? 0} actioned (R:{metrics?.scheduled_reattempts_count ?? 0} · A:{metrics?.address_updates_count ?? 0} · P:{metrics?.prepaid_conversions_count ?? 0}) · Confirmed Deliveries:{" "}
                  {metrics?.confirmed_deliveries_count ?? "N/A"}
                </div>
              </div>

              <div className="rounded-xl border border-slate-200 bg-white p-2.5">
                <div className="flex items-center justify-between text-[11px] text-slate-500">
                  <span>Median Resolution</span>
                  <Clock className="h-3.5 w-3.5 text-slate-400" />
                </div>
                <div className="mt-0.5 text-lg font-bold text-slate-900">
                  {metrics?.median_time_to_resolve_minutes !== null &&
                  metrics?.median_time_to_resolve_minutes !== undefined
                    ? `${metrics.median_time_to_resolve_minutes} min`
                    : "N/A"}
                </div>
                <div className="text-[11px] text-slate-500">Excludes no-reply escalations</div>
              </div>

              <div className="rounded-xl border border-slate-200 bg-white p-2.5">
                <div className="flex items-center justify-between text-[11px] text-slate-500">
                  <span>RTO / Opt-Out / Ops</span>
                  <ShieldAlert className="h-3.5 w-3.5 text-amber-600" />
                </div>
                <div className="mt-0.5 text-lg font-bold text-slate-900">
                  {metrics?.rto_count ?? 0} / {metrics?.opted_out_count ?? 0} /{" "}
                  {metrics?.human_escalated_count ?? 0}
                </div>
                <div className="text-[11px] text-slate-500">RTO · STOP · Human Ops</div>
              </div>

              <div className="rounded-xl border border-slate-200 bg-white p-2.5">
                <div className="flex items-center justify-between text-[11px] text-slate-500">
                  <span>Cost / Actioned (Est. AI)</span>
                  <IndianRupee className="h-3.5 w-3.5 text-slate-500" />
                </div>
                <div className="mt-0.5 flex items-center gap-2">
                  <span className="text-lg font-bold text-slate-900">
                    {metrics?.cost_per_actioned_shipment_inr !== null &&
                    metrics?.cost_per_actioned_shipment_inr !== undefined
                      ? `₹${metrics.cost_per_actioned_shipment_inr}`
                      : "N/A"}
                  </span>
                  <span className="rounded-full bg-slate-100 px-2 py-0.5 text-[10px] font-semibold text-slate-700 ring-1 ring-slate-200">
                    {metrics?.under_inr_10_threshold === true
                      ? "< ₹10 Rescue Target"
                      : "₹10 Rescue Benchmark: N/A"}
                  </span>
                </div>
                <div className="text-[11px] text-slate-500">
                  LLM calls: {metrics?.total_llm_calls ?? 0} · Confirmed Cost/Rescue: N/A
                </div>
              </div>
            </section>

            {/* 3-Column Operations Grid (bounded inside 1366x768 desktop viewport) */}
            <section className="grid grid-cols-1 gap-3 lg:min-h-0 lg:flex-1 lg:grid-cols-12">
              {/* Left: NDR Queue */}
              <div className="flex h-[520px] flex-col rounded-xl border border-slate-200 bg-white lg:col-span-3 lg:h-full lg:min-h-0">
                <div className="shrink-0 border-b border-slate-200 p-2.5">
                  <div className="flex gap-1.5">
                    <button
                      onClick={handleBootstrap}
                      disabled={busy || autoBootstrapping}
                      className="flex flex-1 items-center justify-center gap-1 rounded-lg bg-slate-900 px-2.5 py-1.5 text-[11px] font-semibold text-white hover:bg-slate-800 disabled:opacity-50"
                    >
                      <Sparkles className="h-3 w-3 shrink-0" />
                      <span className="truncate">Spawn Sandbox NDRs</span>
                    </button>
                    <button
                      onClick={handleRunReminders}
                      disabled={busy}
                      title="Run 1-Reminder Check"
                      className="flex items-center justify-center gap-1 rounded-lg border border-slate-200 bg-white px-2.5 py-1.5 text-[11px] font-medium text-slate-700 hover:bg-slate-50 disabled:opacity-50"
                    >
                      <RefreshCw className="h-3 w-3 shrink-0" />
                      <span>Reminders</span>
                    </button>
                  </div>

                  <input
                    value={search}
                    onChange={(e) => setSearch(e.target.value)}
                    placeholder="Search AWB, city, pincode..."
                    className="mt-2 w-full rounded-lg border border-slate-200 px-2.5 py-1 text-xs focus:border-slate-400 focus:outline-none"
                  />
                  <div className="mt-1.5 grid grid-cols-2 gap-1.5">
                    <select
                      aria-label="Status Filter"
                      value={statusFilter}
                      onChange={(e) => setStatusFilter(e.target.value)}
                      className="min-w-0 rounded-lg border border-slate-200 px-2 py-1 text-[11px]"
                    >
                      <option value="">All Statuses</option>
                      <option value="awaiting_reply">awaiting_reply</option>
                      <option value="awaiting_confirmation">awaiting_confirmation</option>
                      <option value="awaiting_pincode">awaiting_pincode</option>
                      <option value="resolved">resolved</option>
                      <option value="escalated_no_reply">escalated_no_reply</option>
                      <option value="opted_out">opted_out</option>
                    </select>
                    <select
                      aria-label="Failure Reason Filter"
                      value={reasonFilter}
                      onChange={(e) => setReasonFilter(e.target.value)}
                      className="min-w-0 rounded-lg border border-slate-200 px-2 py-1 text-[11px]"
                    >
                      <option value="">All Reasons</option>
                      <option value="CUSTOMER_NOT_REACHABLE">CUSTOMER_NOT_REACHABLE</option>
                      <option value="ADDRESS_ISSUE">ADDRESS_ISSUE</option>
                      <option value="COD_NOT_READY">COD_NOT_READY</option>
                      <option value="FUTURE_DELIVERY_REQUESTED">FUTURE_DELIVERY_REQUESTED</option>
                      <option value="CUSTOMER_REFUSED">CUSTOMER_REFUSED</option>
                    </select>
                    <select
                      aria-label="Language Filter"
                      value={langFilter}
                      onChange={(e) => setLangFilter(e.target.value)}
                      className="min-w-0 rounded-lg border border-slate-200 px-2 py-1 text-[11px]"
                    >
                      <option value="">All Langs</option>
                      <option value="en">EN</option>
                      <option value="hi">HI</option>
                      <option value="hinglish">Hinglish</option>
                      <option value="ta">TA</option>
                    </select>
                    <select
                      aria-label="Mode Filter"
                      value={modeFilter}
                      onChange={(e) => setModeFilter(e.target.value)}
                      className="min-w-0 rounded-lg border border-slate-200 px-2 py-1 text-[11px]"
                    >
                      <option value="">AI + Human</option>
                      <option value="ai">AI Mode</option>
                      <option value="human">Human Ops</option>
                    </select>
                  </div>
                </div>

                <div className="min-h-0 flex-1 divide-y divide-slate-100 overflow-y-auto">
                  {autoBootstrapping && (
                    <div className="p-6 text-center text-xs text-slate-600">
                      Connecting to Live TMS Sandbox &amp; ingesting active NDRs...
                    </div>
                  )}
                  {!autoBootstrapping && conversations.length === 0 && (
                    <div className="p-6 text-center text-xs text-slate-500">
                      No matching shipments. Clear filters or click{" "}
                      <strong>Spawn Sandbox NDRs</strong>.
                    </div>
                  )}
                  {conversations.map((c) => (
                    <button
                      key={c.id}
                      onClick={() => setSelectedId(c.id)}
                      className={`w-full p-3 text-left transition hover:bg-slate-50 ${
                        selectedId === c.id ? "bg-slate-100/90" : ""
                      }`}
                    >
                      <div className="flex items-center justify-between gap-2">
                        <span className="font-mono text-xs font-semibold text-slate-900">
                          {c.awb}
                        </span>
                        {outcomeBadge(c.resolved_outcome, c.state, c.opted_out)}
                      </div>
                      <div className="mt-1 flex items-center justify-between text-[11px] text-slate-500">
                        <span>
                          {c.reason_code || "NDR"} · {(c.language || "en").toUpperCase()}
                        </span>
                        <span>{c.customer_phone_masked || "masked"}</span>
                      </div>
                      {c.last_message_preview && (
                        <p className="mt-1 truncate text-[11px] text-slate-600">
                          {c.last_message_preview}
                        </p>
                      )}
                    </button>
                  ))}
                </div>
              </div>

              {/* Center: WhatsApp Web Chat Pane + Simulator */}
              <div className="flex h-[560px] flex-col rounded-xl border border-slate-200 bg-white lg:col-span-5 lg:h-full lg:min-h-0">
                {!detail ? (
                  <div className="flex flex-1 items-center justify-center p-4 text-center text-xs text-slate-500">
                    {autoBootstrapping
                      ? "Connecting to Live TMS Sandbox & ingesting active NDRs..."
                      : "Select a shipment from the queue to inspect or simulate recovery chat."}
                  </div>
                ) : (
                  <>
                    {/* Chat Header */}
                    <div className="flex shrink-0 flex-wrap items-center justify-between gap-2 border-b border-slate-200 px-3.5 py-2">
                      <div>
                        <div className="flex items-center gap-2">
                          <span className="font-mono text-sm font-semibold text-slate-900">
                            {detail.shipment.awb}
                          </span>
                          <span className="rounded bg-slate-100 px-1.5 py-0.5 text-[10px] font-medium text-slate-700">
                            {(detail.conversation.language || "en").toUpperCase()}
                          </span>
                        </div>
                        <div className="text-[11px] text-slate-500">
                          Mode:{" "}
                          <strong className="text-slate-700">
                            {detail.conversation.assigned_mode.toUpperCase()}
                          </strong>{" "}
                          · State: {detail.conversation.state}
                        </div>
                      </div>

                      <div className="flex items-center gap-2">
                        <button
                          onClick={handleVoiceCall}
                          disabled={busy}
                          className="flex items-center gap-1 rounded-lg border border-slate-200 bg-white px-2.5 py-1.5 text-xs font-medium text-slate-700 hover:bg-slate-50"
                        >
                          <PhoneCall className="h-3.5 w-3.5 text-emerald-600" />
                          Voice Call
                        </button>
                        <button
                          onClick={handleTakeoverToggle}
                          disabled={busy}
                          className={`flex items-center gap-1 rounded-lg px-2.5 py-1.5 text-xs font-semibold ${
                            detail.conversation.assigned_mode === "human"
                              ? "bg-indigo-600 text-white hover:bg-indigo-700"
                              : "border border-slate-200 bg-white text-slate-800 hover:bg-slate-50"
                          }`}
                        >
                          <UserCheck className="h-3.5 w-3.5" />
                          {detail.conversation.assigned_mode === "human"
                            ? "Release to AI"
                            : "Take Over"}
                        </button>
                      </div>
                    </div>

                    {voicePreview && (
                      <div className="shrink-0 border-b border-emerald-200 bg-emerald-50 px-3.5 py-1.5 text-xs text-emerald-900">
                        <div className="font-semibold">
                          Outbound IVR Voice Script ({voicePreview.language.toUpperCase()})
                        </div>
                        <p className="mt-0.5 text-[11px]">{voicePreview.ivr_script}</p>
                      </div>
                    )}

                    {/* Authentic WhatsApp Canvas (#EFEAE2) */}
                    <div
                      className="min-h-0 flex-1 space-y-2.5 overflow-y-auto p-3.5"
                      style={{ backgroundColor: "#EFEAE2" }}
                    >
                      {detail.messages.map((m) => {
                        const isCustomer = m.sender === "customer";
                        return (
                          <div
                            key={m.id}
                            className={`flex flex-col ${
                              isCustomer ? "items-start" : "items-end"
                            }`}
                          >
                            <div
                              className="max-w-[85%] rounded-lg px-3 py-2 text-xs text-slate-900 shadow-sm"
                              style={{
                                backgroundColor: isCustomer ? "#FFFFFF" : "#D9FDD3",
                              }}
                            >
                              <div className="mb-1 flex items-center justify-between gap-2 text-[10px] text-slate-500">
                                <span className="font-semibold uppercase">{m.sender}</span>
                                {!isCustomer && gateBadge(m.resolution_source)}
                              </div>
                              <p className="whitespace-pre-wrap leading-relaxed">{m.text}</p>
                            </div>
                          </div>
                        );
                      })}
                    </div>

                    {/* Human Operator Reply Bar */}
                    {detail.conversation.assigned_mode === "human" && (
                      <div className="shrink-0 space-y-1.5 border-t border-indigo-200 bg-indigo-50 px-3 py-2">
                        {detail.shipment.opted_out && (
                          <div className="rounded border border-rose-200 bg-rose-50 px-2.5 py-1 text-[11px] font-medium text-rose-800">
                            Customer opted out (STOP) — recovery TMS writes blocked (HTTP 409).
                          </div>
                        )}
                        <div className="flex flex-wrap items-center gap-1.5">
                          <select
                            aria-label="Manual TMS Action"
                            value={opsAction}
                            disabled={busy || detail.shipment.opted_out}
                            onChange={(e) => {
                              setOpsAction(e.target.value);
                              setOpsConfirmPending(false);
                            }}
                            className="rounded-lg border border-indigo-200 bg-white px-2 py-1 text-[11px] disabled:opacity-50"
                          >
                            <option value="">Reply Only</option>
                            <option value="reattempt">Schedule Reattempt</option>
                            <option value="address_update">Update Address</option>
                            <option value="prepaid">Switch Prepaid</option>
                            <option value="rto">Confirm RTO</option>
                          </select>
                          <input
                            value={opsInput}
                            onChange={(e) => setOpsInput(e.target.value)}
                            onKeyDown={(e) => {
                              if (e.key === "Enter" && !opsAction) void handleSendOpsMessage(false);
                            }}
                            placeholder="Type human operator reply..."
                            className="min-w-0 flex-1 rounded-lg border border-indigo-200 bg-white px-2.5 py-1 text-xs focus:outline-none"
                          />
                          {!opsAction ? (
                            <button
                              onClick={() => void handleSendOpsMessage(false)}
                              disabled={busy || !opsInput.trim()}
                              className="rounded-lg bg-indigo-600 px-3 py-1 text-xs font-semibold text-white hover:bg-indigo-700 disabled:opacity-50"
                            >
                              Send Ops
                            </button>
                          ) : !opsConfirmPending ? (
                            <button
                              onClick={() => void handleSendOpsMessage(false)}
                              disabled={busy || detail.shipment.opted_out}
                              className="rounded-lg bg-indigo-600 px-3 py-1 text-xs font-semibold text-white hover:bg-indigo-700 disabled:opacity-50"
                            >
                              Review Action
                            </button>
                          ) : null}
                        </div>

                        {opsAction === "reattempt" && (
                          <div className="grid grid-cols-2 gap-1.5">
                            <input
                              type="date"
                              aria-label="Reattempt Date (IST)"
                              value={opsReattemptDate}
                              onChange={(e) => {
                                setOpsReattemptDate(e.target.value);
                                setOpsConfirmPending(false);
                              }}
                              className="rounded border border-indigo-200 bg-white px-2 py-1 text-[11px]"
                            />
                            <select
                              aria-label="Reattempt Slot"
                              value={opsReattemptSlot}
                              onChange={(e) => {
                                setOpsReattemptSlot(
                                  e.target.value as "morning" | "afternoon" | "evening"
                                );
                                setOpsConfirmPending(false);
                              }}
                              className="rounded border border-indigo-200 bg-white px-2 py-1 text-[11px]"
                            >
                              <option value="morning">morning</option>
                              <option value="afternoon">afternoon</option>
                              <option value="evening">evening</option>
                            </select>
                          </div>
                        )}

                        {opsAction === "address_update" && (
                          <div className="grid grid-cols-2 gap-1.5 sm:grid-cols-4">
                            <input
                              type="text"
                              placeholder="Address Line 1"
                              value={opsAddrLine1}
                              onChange={(e) => {
                                setOpsAddrLine1(e.target.value);
                                setOpsConfirmPending(false);
                              }}
                              className="rounded border border-indigo-200 bg-white px-2 py-1 text-[11px]"
                            />
                            <input
                              type="text"
                              placeholder="Landmark"
                              value={opsAddrLandmark}
                              onChange={(e) => {
                                setOpsAddrLandmark(e.target.value);
                                setOpsConfirmPending(false);
                              }}
                              className="rounded border border-indigo-200 bg-white px-2 py-1 text-[11px]"
                            />
                            <input
                              type="text"
                              placeholder="City"
                              value={opsAddrCity}
                              onChange={(e) => {
                                setOpsAddrCity(e.target.value);
                                setOpsConfirmPending(false);
                              }}
                              className="rounded border border-indigo-200 bg-white px-2 py-1 text-[11px]"
                            />
                            <input
                              type="text"
                              placeholder="6-digit Pincode"
                              value={opsAddrPincode}
                              onChange={(e) => {
                                setOpsAddrPincode(e.target.value);
                                setOpsConfirmPending(false);
                              }}
                              className="rounded border border-indigo-200 bg-white px-2 py-1 text-[11px]"
                            />
                          </div>
                        )}

                        {opsConfirmPending && opsAction && (
                          <div className="flex flex-wrap items-center justify-between gap-2 rounded-lg border border-amber-300 bg-amber-50 px-2.5 py-1.5 text-[11px] text-amber-900">
                            <span>
                              Confirm TMS write: <strong>{opsAction}</strong>
                              {opsAction === "reattempt"
                                ? ` (${opsReattemptDate} · ${opsReattemptSlot})`
                                : opsAction === "address_update"
                                ? ` (${opsAddrCity.trim()} ${opsAddrPincode.trim()})`
                                : ""}{" "}
                              for {detail.shipment.awb}?
                            </span>
                            <div className="flex items-center gap-1.5">
                              <button
                                onClick={() => setOpsConfirmPending(false)}
                                disabled={busy}
                                className="rounded border border-slate-300 bg-white px-2.5 py-0.5 font-medium text-slate-700 hover:bg-slate-50"
                              >
                                Cancel
                              </button>
                              <button
                                onClick={() => void handleSendOpsMessage(true)}
                                disabled={busy}
                                className="rounded bg-emerald-700 px-2.5 py-0.5 font-semibold text-white hover:bg-emerald-800 disabled:opacity-50"
                              >
                                Confirm &amp; Execute
                              </button>
                            </div>
                          </div>
                        )}
                      </div>
                    )}

                    {/* Pinned Customer WhatsApp Simulator */}
                    <div className="shrink-0 border-t border-slate-200 bg-slate-50 p-2.5">
                      <div className="mb-1.5 flex flex-wrap gap-1">
                        {TEST_CHIPS.map((chip) => (
                          <button
                            key={chip.label}
                            onClick={() => void handleCustomerReply(chip.text)}
                            disabled={busy}
                            className="rounded-full border border-slate-200 bg-white px-2 py-0.5 text-[10px] font-medium text-slate-700 hover:bg-slate-100"
                          >
                            {chip.label}
                          </button>
                        ))}
                      </div>
                      <div className="flex items-center gap-2">
                        <input
                          value={customerInput}
                          onChange={(e) => setCustomerInput(e.target.value)}
                          onKeyDown={(e) => {
                            if (e.key === "Enter") void handleCustomerReply();
                          }}
                          placeholder="Simulate customer WhatsApp reply (EN / HI / Hinglish / TA)..."
                          className="min-w-0 flex-1 rounded-lg border border-slate-300 bg-white px-3 py-1.5 text-xs focus:border-slate-500 focus:outline-none"
                        />
                        <button
                          onClick={() => void handleCustomerReply()}
                          disabled={busy}
                          className="flex shrink-0 items-center gap-1 rounded-lg bg-emerald-600 px-3 py-1.5 text-xs font-semibold text-white hover:bg-emerald-700 disabled:opacity-50"
                        >
                          <Send className="h-3.5 w-3.5" />
                          Send
                        </button>
                      </div>
                    </div>
                  </>
                )}
              </div>

              {/* Right: Shipment Card, Timeline & Idempotency Ledger */}
              <div className="flex h-[520px] flex-col gap-3 overflow-y-auto pr-0.5 lg:col-span-4 lg:h-full lg:min-h-0">
                {detail && (
                  <>
                    <div className="rounded-xl border border-slate-200 bg-white p-4">
                      <h2 className="text-xs font-semibold uppercase tracking-wide text-slate-500">
                        Shipment Details (PII Masked)
                      </h2>
                      <div className="mt-2.5 grid grid-cols-2 gap-y-2 text-xs">
                        <span className="text-slate-500">AWB</span>
                        <span className="font-mono font-semibold">{detail.shipment.awb}</span>
                        <span className="text-slate-500">Status</span>
                        <span className="font-semibold text-slate-900">
                          {detail.shipment.status}
                        </span>
                        <span className="text-slate-500">Reason</span>
                        <span>{detail.shipment.reason_code || "—"}</span>
                        <span className="text-slate-500">COD Amount</span>
                        <span>₹{detail.shipment.cod_amount ?? 0}</span>
                        <span className="text-slate-500">Customer Phone</span>
                        <span className="font-mono">
                          {detail.shipment.customer_phone_masked || "—"}
                        </span>
                        <span className="text-slate-500">City / Pincode</span>
                        <span>
                          {detail.shipment.city || "—"} · {detail.shipment.pincode || "—"}
                        </span>
                      </div>
                    </div>

                    <div className="rounded-xl border border-slate-200 bg-white p-4">
                      <h2 className="text-xs font-semibold uppercase tracking-wide text-slate-500">
                        Chronological Event Timeline
                      </h2>
                      <div className="mt-2.5 space-y-2.5">
                        {detail.timeline.map((ev) => (
                          <div
                            key={ev.id}
                            className="border-l-2 border-slate-200 pl-3 text-xs"
                          >
                            <div className="flex items-center justify-between">
                              <span className="font-semibold text-slate-800">{ev.event_type}</span>
                              <span className="text-[10px] text-slate-400">{ev.actor}</span>
                            </div>
                            <p className="text-[11px] text-slate-600">{ev.summary}</p>
                          </div>
                        ))}
                      </div>
                    </div>

                    <div className="rounded-xl border border-slate-200 bg-white p-4">
                      <h2 className="text-xs font-semibold uppercase tracking-wide text-slate-500">
                        TMS Idempotency Ledger
                      </h2>
                      {detail.idempotency_records.length === 0 ? (
                        <p className="mt-2 text-xs text-slate-500">
                          No TMS write-backs executed yet for this shipment.
                        </p>
                      ) : (
                        <div className="mt-2 overflow-x-auto">
                          <table className="w-full text-left text-[11px]">
                            <thead>
                              <tr className="border-b border-slate-200 text-slate-500">
                                <th className="py-1">Action</th>
                                <th className="py-1">Status</th>
                                <th className="py-1">Tries</th>
                                <th className="py-1">Idempotency Key</th>
                              </tr>
                            </thead>
                            <tbody className="divide-y divide-slate-100">
                              {detail.idempotency_records.map((rec) => (
                                <tr key={rec.id}>
                                  <td className="py-1.5 font-medium">{rec.action_type}</td>
                                  <td className="py-1.5">
                                    <span className="rounded bg-emerald-50 px-1.5 py-0.5 text-[10px] font-semibold text-emerald-700">
                                      {rec.status}
                                    </span>
                                  </td>
                                  <td className="py-1.5">{rec.attempt_count}</td>
                                  <td className="py-1.5 font-mono text-[10px] text-slate-500">
                                    {rec.idempotency_key.slice(0, 12)}...
                                  </td>
                                </tr>
                              ))}
                            </tbody>
                          </table>
                        </div>
                      )}
                    </div>
                  </>
                )}
              </div>
            </section>
          </>
        )}

        {/* TAB 2: ADAPTIVE PATTERN KB */}
        {tab === "patterns" && (
          <div className="grid grid-cols-1 gap-4 lg:grid-cols-2">
            <div className="rounded-xl border border-slate-200 bg-white p-5">
              <h2 className="text-sm font-semibold text-slate-900">
                Pending Pattern Candidates (Human-in-the-Loop Gate 2)
              </h2>
              <p className="mt-1 text-xs text-slate-500">
                Privacy-safe cue signatures extracted from unresolved turns (never raw customer
                text). Approved patterns resolve future matching cue sets deterministically at ₹0
                LLM cost.
              </p>
              <div className="mt-4 space-y-2.5">
                {patterns.candidates.length === 0 && (
                  <p className="text-xs text-slate-500">No pattern candidates queued yet.</p>
                )}
                {patterns.candidates.map((c) => (
                  <div
                    key={c.id}
                    className="flex items-center justify-between gap-3 rounded-lg border border-slate-200 p-3 text-xs"
                  >
                    <div>
                      <div className="font-medium text-slate-900">{c.scrubbed_sample}</div>
                      <div className="mt-0.5 text-[11px] text-slate-500">
                        Lang: {c.language} · Intent: {c.proposed_intent} · Status: {c.status}
                      </div>
                    </div>
                    {c.status === "pending_approval" && (
                      <div className="flex items-center gap-1.5">
                        <button
                          onClick={() =>
                            void api
                              .approveCandidate(c.id)
                              .then(() => api.listPatterns().then(setPatterns))
                              .catch((err) =>
                                setErrorMsg(
                                  err instanceof Error ? err.message : "Approve failed."
                                )
                              )
                          }
                          className="rounded bg-emerald-600 px-2.5 py-1 text-xs font-medium text-white hover:bg-emerald-700"
                        >
                          Approve
                        </button>
                        <button
                          onClick={() =>
                            void api
                              .rejectCandidate(c.id)
                              .then(() => api.listPatterns().then(setPatterns))
                              .catch((err) =>
                                setErrorMsg(err instanceof Error ? err.message : "Reject failed.")
                              )
                          }
                          className="rounded border border-slate-200 px-2.5 py-1 text-xs text-slate-700 hover:bg-slate-50"
                        >
                          Reject
                        </button>
                      </div>
                    )}
                  </div>
                ))}
              </div>
            </div>

            <div className="min-w-0 overflow-hidden rounded-xl border border-slate-200 bg-white p-5">
              <h2 className="text-sm font-semibold text-slate-900">
                Approved Reusable Knowledge Base
              </h2>
              <p className="mt-1 text-xs text-slate-500">
                Structured allowlisted cues and relative IST slots only (raw customer text is
                disallowed).
              </p>
              <div className="mt-3 grid grid-cols-1 gap-2 sm:grid-cols-12">
                <select
                  aria-label="Primary Cue Tag"
                  value={primaryCue}
                  onChange={(e) => setPrimaryCue(e.target.value)}
                  className="w-full min-w-0 rounded-lg border border-slate-200 px-2.5 py-1.5 text-xs sm:col-span-6"
                >
                  {(patterns.available_cue_tags || DEFAULT_CUE_TAGS).map((tag) => (
                    <option key={tag} value={tag}>
                      Cue 1: {tag}
                    </option>
                  ))}
                </select>
                <select
                  aria-label="Secondary Cue Tag"
                  value={secondaryCue}
                  onChange={(e) => setSecondaryCue(e.target.value)}
                  className="w-full min-w-0 rounded-lg border border-slate-200 px-2.5 py-1.5 text-xs sm:col-span-6"
                >
                  <option value="">Cue 2: (none)</option>
                  {(patterns.available_cue_tags || DEFAULT_CUE_TAGS).map((tag) => (
                    <option key={tag} value={tag}>
                      Cue 2: {tag}
                    </option>
                  ))}
                </select>
                <select
                  aria-label="Pattern Language"
                  value={newPatternLang}
                  onChange={(e) => setNewPatternLang(e.target.value)}
                  className="w-full min-w-0 rounded-lg border border-slate-200 px-2.5 py-1.5 text-xs sm:col-span-3"
                >
                  <option value="en">EN</option>
                  <option value="hi">HI</option>
                  <option value="hinglish">Hinglish</option>
                  <option value="ta">TA</option>
                </select>
                <select
                  aria-label="Pattern Intent"
                  value={newPatternIntent}
                  onChange={(e) =>
                    setNewPatternIntent(e.target.value as "reattempt" | "prepaid" | "rto")
                  }
                  className="w-full min-w-0 rounded-lg border border-slate-200 px-2.5 py-1.5 text-xs sm:col-span-3"
                >
                  <option value="reattempt">reattempt</option>
                  <option value="prepaid">prepaid</option>
                  <option value="rto">rto</option>
                </select>
                {newPatternIntent === "reattempt" && (
                  <>
                    <select
                      aria-label="Relative Day Offset"
                      value={newPatternDayOffset}
                      onChange={(e) => setNewPatternDayOffset(Number(e.target.value))}
                      className="w-full min-w-0 rounded-lg border border-slate-200 px-2.5 py-1.5 text-xs sm:col-span-3"
                    >
                      <option value={0}>Today (+0d)</option>
                      <option value={1}>Tomorrow (+1d)</option>
                      <option value={2}>Day after (+2d)</option>
                      <option value={3}>+3 days</option>
                    </select>
                    <select
                      aria-label="Delivery Slot"
                      value={newPatternSlot}
                      onChange={(e) =>
                        setNewPatternSlot(e.target.value as "morning" | "afternoon" | "evening")
                      }
                      className="w-full min-w-0 rounded-lg border border-slate-200 px-2.5 py-1.5 text-xs sm:col-span-3"
                    >
                      <option value="morning">morning</option>
                      <option value="afternoon">afternoon</option>
                      <option value="evening">evening</option>
                    </select>
                  </>
                )}
                {newPatternIntent === "rto" && (
                  <select
                    aria-label="RTO Reason"
                    value={newPatternRtoReason}
                    onChange={(e) => setNewPatternRtoReason(e.target.value)}
                    className="w-full min-w-0 rounded-lg border border-slate-200 px-2.5 py-1.5 text-xs sm:col-span-6"
                  >
                    <option value="customer_requested_return">customer_requested_return</option>
                    <option value="refused_delivery">refused_delivery</option>
                    <option value="not_ordered">not_ordered</option>
                    <option value="price_or_payment_issue">price_or_payment_issue</option>
                    <option value="other">other</option>
                  </select>
                )}
                <button
                  onClick={handleAddPattern}
                  className="w-full rounded-lg bg-slate-900 px-3 py-1.5 text-xs font-semibold text-white hover:bg-slate-800 sm:col-span-12"
                >
                  Add Structured Pattern
                </button>
              </div>
              <div className="mt-4 space-y-2">
                {patterns.approved.length === 0 && (
                  <p className="text-xs text-slate-500">No approved custom patterns yet.</p>
                )}
                {patterns.approved.map((p) => (
                  <div
                    key={p.id}
                    className="flex items-center justify-between gap-2 rounded-lg border border-slate-200 px-3 py-2 text-xs"
                  >
                    <div className="min-w-0">
                      <div className="truncate font-medium text-slate-900">{p.pattern_text}</div>
                      <div className="text-[11px] text-slate-500">
                        {p.language} · {p.intent} · Uses: {p.usage_count}
                      </div>
                    </div>
                    <span className="shrink-0 rounded-full bg-emerald-50 px-2 py-0.5 text-[10px] font-semibold text-emerald-700">
                      ACTIVE
                    </span>
                  </div>
                ))}
              </div>
            </div>
          </div>
        )}

        {/* TAB 3: BRAND POLICIES */}
        {tab === "brands" && (
          <div className="grid grid-cols-1 gap-4 lg:grid-cols-2">
            <div className="rounded-xl border border-slate-200 bg-white p-5">
              <h2 className="text-sm font-semibold text-slate-900">Configure Brand Policy</h2>
              <div className="mt-3 space-y-3 text-xs">
                <div>
                  <label className="block font-medium text-slate-700">Brand Name</label>
                  <input
                    value={brandName}
                    onChange={(e) => setBrandName(e.target.value)}
                    className="mt-1 w-full rounded-lg border border-slate-200 px-3 py-1.5"
                  />
                </div>
                <div>
                  <label className="block font-medium text-slate-700">Messaging Tone</label>
                  <input
                    value={brandTone}
                    onChange={(e) => setBrandTone(e.target.value)}
                    className="mt-1 w-full rounded-lg border border-slate-200 px-3 py-1.5"
                  />
                </div>
                <div>
                  <label className="block font-medium text-slate-700">
                    Allowed Actions (comma-separated)
                  </label>
                  <input
                    value={brandActions}
                    onChange={(e) => setBrandActions(e.target.value)}
                    className="mt-1 w-full rounded-lg border border-slate-200 px-3 py-1.5"
                  />
                </div>
                <div>
                  <label className="block font-medium text-slate-700">
                    Supported Languages (comma-separated)
                  </label>
                  <input
                    value={brandLangs}
                    onChange={(e) => setBrandLangs(e.target.value)}
                    className="mt-1 w-full rounded-lg border border-slate-200 px-3 py-1.5"
                  />
                </div>
                <button
                  onClick={handleSaveBrand}
                  disabled={busy}
                  className="rounded-lg bg-slate-900 px-4 py-2 text-xs font-semibold text-white hover:bg-slate-800"
                >
                  Save Brand Policy
                </button>
              </div>
            </div>

            <div className="rounded-xl border border-slate-200 bg-white p-5">
              <h2 className="text-sm font-semibold text-slate-900">Saved Brand Configurations</h2>
              <div className="mt-3 space-y-2.5">
                {brands.length === 0 && (
                  <p className="text-xs text-slate-500">No custom brand policies configured yet.</p>
                )}
                {brands.map((b) => (
                  <div key={b.brand} className="rounded-lg border border-slate-200 p-3 text-xs">
                    <div className="font-semibold text-slate-900">{b.brand}</div>
                    <div className="mt-1 text-slate-600">Tone: {b.tone}</div>
                    <div className="mt-0.5 text-slate-600">
                      Actions: {b.allowed_actions.join(", ")}
                    </div>
                    <div className="mt-0.5 text-slate-600">
                      Languages: {b.languages.join(", ")}
                    </div>
                  </div>
                ))}
              </div>
            </div>
          </div>
        )}

        {/* TAB 4: 300-CONV EVAL & ARCHITECTURE */}
        {tab === "eval" && (
          <div className="space-y-4">
            {evalError ? (
              <div className="flex items-center justify-between rounded-xl border border-rose-200 bg-rose-50 p-5 text-xs text-rose-800">
                <div>
                  <div className="font-semibold">Failed to load evaluation summary</div>
                  <div className="mt-1">{evalError}</div>
                </div>
                <button
                  onClick={() => {
                    setEvalError(null);
                    void api
                      .getEvalSummary()
                      .then(setEvalSummary)
                      .catch((e) => setEvalError(e instanceof Error ? e.message : String(e)));
                  }}
                  className="rounded-lg bg-rose-700 px-3 py-1.5 font-semibold text-white hover:bg-rose-800"
                >
                  Retry
                </button>
              </div>
            ) : !evalSummary?.eval_report ? (
              <div className="rounded-xl border border-slate-200 bg-white p-6 text-xs text-slate-600">
                No <code>docs/eval_report.json</code> found on this server. Run{" "}
                <code>evaluation/run_eval.py</code> locally to generate offline simulated aggregate
                metrics.
              </div>
            ) : (
              <>
                <div className="rounded-xl border border-sky-200 bg-sky-50 px-4 py-2.5 text-xs text-sky-900">
                  <strong>Offline Simulated Evaluation (Mock TMS — Not Live Delivery):</strong>{" "}
                  Measures intent/action classification accuracy and mock-TMS booking invariants on
                  300 synthetic/pilot conversations.{" "}
                  {evalSummary.eval_report.is_simulated_offline === undefined
                    ? "Legacy report snapshot detected; actioned intents shown instead of confirmed deliveries."
                    : evalSummary.eval_report.ai_cost_note ||
                      "Estimated AI token cost only; excludes WhatsApp/messaging and operator labor costs."}
                </div>

                <div className="grid grid-cols-2 gap-3 md:grid-cols-4">
                  <div className="rounded-xl border border-slate-200 bg-white p-4">
                    <div className="text-xs text-slate-500">
                      300-Conv Intent Accuracy (Simulated)
                    </div>
                    <div className="mt-1 text-2xl font-bold text-emerald-700">
                      {evalSummary.eval_report.overall_accuracy_pct}%
                    </div>
                    <div className="text-[11px] text-slate-500">
                      {evalSummary.eval_report.passed_conversations} /{" "}
                      {evalSummary.eval_report.total_conversations} simulated passes
                    </div>
                  </div>
                  <div className="rounded-xl border border-slate-200 bg-white p-4">
                    <div className="text-xs text-slate-500">
                      Est. AI Cost / Actioned Intent
                    </div>
                    <div className="mt-1 text-2xl font-bold text-slate-900">
                      {evalSummary.eval_report.cost_per_actioned_shipment_inr !== null &&
                      evalSummary.eval_report.cost_per_actioned_shipment_inr !== undefined
                        ? `₹${evalSummary.eval_report.cost_per_actioned_shipment_inr}`
                        : "N/A"}
                    </div>
                    <div className="text-[11px] text-slate-600">
                      Confirmed Cost / Rescue: N/A · ₹10 Benchmark: Unverified
                    </div>
                  </div>
                  <div className="rounded-xl border border-slate-200 bg-white p-4">
                    <div className="text-xs text-slate-500">Double-Bookings (Simulated)</div>
                    <div className="mt-1 flex items-center gap-1.5 text-2xl font-bold text-emerald-700">
                      {evalSummary.eval_report.double_booking_count}
                      {evalSummary.eval_report.double_booking_count === 0 ? (
                        <CheckCircle2 className="h-5 w-5" />
                      ) : (
                        <XCircle className="h-5 w-5 text-rose-600" />
                      )}
                    </div>
                    <div className="text-[11px] text-slate-500">
                      Mock Idempotency + Lost-Write Reconciled
                    </div>
                  </div>
                  <div className="rounded-xl border border-slate-200 bg-white p-4">
                    <div className="text-xs text-slate-500">Actioned Intents (Simulated)</div>
                    <div className="mt-1 text-2xl font-bold text-slate-900">
                      {evalSummary.eval_report.actioned_shipments_count ?? "N/A"}
                    </div>
                    <div className="text-[11px] text-slate-500">
                      Confirmed Rescued: N/A (Mock TMS) · Reattempt + Addr + Prepaid
                    </div>
                  </div>
                </div>

                <div className="grid grid-cols-1 gap-4 md:grid-cols-2">
                  <div className="rounded-xl border border-slate-200 bg-white p-5">
                    <h3 className="text-sm font-semibold text-slate-900">
                      Accuracy by Action (All 9 Gold Outcomes)
                    </h3>
                    <div className="mt-3 space-y-2">
                      {Object.entries(evalSummary.eval_report.per_action_accuracy_pct).map(
                        ([act, pct]) => (
                          <div key={act} className="text-xs">
                            <div className="flex justify-between">
                              <span className="font-medium">{act}</span>
                              <span>{pct}%</span>
                            </div>
                            <div className="mt-1 h-2 rounded-full bg-slate-100">
                              <div
                                className="h-2 rounded-full bg-emerald-600"
                                style={{ width: `${pct}%` }}
                              />
                            </div>
                          </div>
                        )
                      )}
                    </div>
                  </div>

                  <div className="rounded-xl border border-slate-200 bg-white p-5">
                    <h3 className="text-sm font-semibold text-slate-900">
                      Accuracy by Language & Gate Split
                    </h3>
                    <div className="mt-3 space-y-2">
                      {Object.entries(evalSummary.eval_report.per_language_accuracy_pct).map(
                        ([lg, pct]) => (
                          <div key={lg} className="text-xs">
                            <div className="flex justify-between">
                              <span className="font-medium uppercase">{lg}</span>
                              <span>{pct}%</span>
                            </div>
                            <div className="mt-1 h-2 rounded-full bg-slate-100">
                              <div
                                className="h-2 rounded-full bg-slate-900"
                                style={{ width: `${pct}%` }}
                              />
                            </div>
                          </div>
                        )
                      )}
                    </div>
                    <div className="mt-5 border-t border-slate-100 pt-3">
                      <div className="text-xs font-semibold text-slate-700">
                        Resolution Gate Breakdown
                      </div>
                      <div className="mt-2 flex flex-wrap gap-2">
                        {Object.entries(
                          evalSummary.eval_report.gate_resolution_breakdown_pct
                        ).map(([g, pct]) => (
                          <span
                            key={g}
                            className="rounded-full bg-slate-100 px-3 py-1 text-xs font-medium text-slate-800"
                          >
                            {g}: {pct}%
                          </span>
                        ))}
                      </div>
                    </div>
                  </div>
                </div>
              </>
            )}
          </div>
        )}
          </>
        )}
      </main>
    </div>
  );
}
