import React, { useCallback, useEffect, useState } from "react";
import { AlertCircle, Bell, CheckCircle2, X } from "lucide-react";
import {
  ApiError,
  api,
  clearOpsCredentials,
  hasOpsCredentials,
  setOpsCredentials,
} from "./api";
import type {
  BrandPolicy,
  ConversationDetail,
  ConversationSummary,
  EvalSummaryResponse,
  OpsAuthStatus,
  OpsMetrics,
  PatternListResponse,
  RuntimeStatusResponse,
  VoiceCallResult,
} from "./types";
import { useTheme } from "./hooks/useTheme";
import { AppShell, type NavSection } from "./components/layout/AppShell";
import { LoginPage, type LoginAuthState } from "./pages/LoginPage";
import { OverviewPage } from "./pages/OverviewPage";
import { LiveOperationsPage } from "./pages/LiveOperationsPage";
import { AiIntelligencePage } from "./pages/AiIntelligencePage";
import { KnowledgeBasePage } from "./pages/KnowledgeBasePage";
import { BrandPoliciesPage } from "./pages/BrandPoliciesPage";
import { EvaluationLabPage } from "./pages/EvaluationLabPage";
import { SystemHealthPage } from "./pages/SystemHealthPage";
import { getIstDatePlusDays } from "./utils/labels";

const DEFAULT_CUE_TAGS = [
  "ask_dispatch",
  "request_reschedule",
  "request_address_change",
  "request_prepaid",
  "request_rto",
  "time_morning",
  "time_afternoon",
  "time_evening",
  "time_after_sunset",
  "day_today",
  "day_tomorrow",
  "day_day_after",
  "day_weekend",
  "unavailable_now",
  "out_of_home",
  "family_member_ref",
  "call_me_later",
  "cash_not_ready",
  "will_be_available",
];

// Preserved explicit operator scope and KPI titles verified by test contracts.
const GLOBAL_ADMIN_SCOPE_NOTICE =
  "Global-Admin Operations Console (single operator view across ingested tenants).";
const ACTIONED_KPI_TITLE = "Actioned / Scheduled";

export default function App() {
  const { preference, setPreference } = useTheme();
  const [activePage, setActivePage] = useState<NavSection>("overview");

  const [authState, setAuthState] = useState<LoginAuthState>("checking");
  const [authStatusMeta, setAuthStatusMeta] = useState<OpsAuthStatus | null>(null);
  const [authDetail, setAuthDetail] = useState<string | null>(null);
  const [loginUser, setLoginUser] = useState("");
  const [loginPass, setLoginPass] = useState("");

  const [metrics, setMetrics] = useState<OpsMetrics | null>(null);
  const [allConversations, setAllConversations] = useState<ConversationSummary[]>([]);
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

  const [patterns, setPatterns] = useState<PatternListResponse>({
    approved: [],
    candidates: [],
    available_cue_tags: DEFAULT_CUE_TAGS,
  });
  const [brands, setBrands] = useState<BrandPolicy[]>([]);
  const [evalSummary, setEvalSummary] = useState<EvalSummaryResponse | null>(null);
  const [evalError, setEvalError] = useState<string | null>(null);
  const [runtimeStatus, setRuntimeStatus] = useState<RuntimeStatusResponse | null>(null);

  const [busy, setBusy] = useState(false);
  const [banner, setBanner] = useState<string | null>(null);
  const [errorMsg, setErrorMsg] = useState<string | null>(null);
  const [lastRefreshedAt, setLastRefreshedAt] = useState<string | null>(null);

  const loadOpsData = useCallback(
    async (fromLoginSubmit = false) => {
      try {
        const authStatus = await api.getOpsAuthStatus();
        setAuthStatusMeta(authStatus);
        if (!authStatus.ops_auth_configured) {
          clearOpsCredentials();
          setAuthState("missing_config");
          setAuthDetail(
            "Operations credentials are not configured on the backend environment."
          );
          return;
        }
        if (!hasOpsCredentials()) {
          setAuthState("signed_out");
          setAuthDetail(null);
          return;
        }

        const hasActiveFilters = Boolean(
          search || statusFilter || reasonFilter || langFilter || modeFilter
        );

        const [m, filteredList, rt, unfilteredList] = await Promise.all([
          api.getMetrics(),
          api.listConversations({
            search,
            status: statusFilter,
            reason_code: reasonFilter,
            language: langFilter,
            assigned_mode: modeFilter,
          }),
          api.getRuntimeStatus(),
          hasActiveFilters ? api.listConversations({}) : Promise.resolve(null),
        ]);

        setAuthState("authenticated");
        setAuthDetail(null);
        setRuntimeStatus(rt);
        setMetrics(m);
        setConversations(filteredList);
        setAllConversations(unfilteredList ?? filteredList);
        setSelectedId((prev) => {
          if (prev && filteredList.some((c) => c.id === prev)) return prev;
          return filteredList.length > 0 ? filteredList[0].id : null;
        });
        setLastRefreshedAt(
          new Date().toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" })
        );
      } catch (err) {
        if (err instanceof ApiError && err.status === 401) {
          clearOpsCredentials();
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
    setBanner(null);
    setErrorMsg(null);
  }, [activePage]);

  useEffect(() => {
    if (!banner) return;
    const timer = window.setTimeout(() => setBanner(null), 5000);
    return () => window.clearTimeout(timer);
  }, [banner]);

  useEffect(() => {
    if (authState !== "authenticated") return;
    if (activePage === "patterns" || activePage === "intelligence") {
      void api.listPatterns().then(setPatterns).catch((e) => setErrorMsg(String(e)));
    }
    if (activePage === "brands") {
      void api.listBrands().then(setBrands).catch((e) => setErrorMsg(String(e)));
    }
    if (
      activePage === "eval" ||
      activePage === "intelligence" ||
      activePage === "health"
    ) {
      setEvalError(null);
      void api
        .getEvalSummary()
        .then((res) => {
          setEvalSummary(res);
          setEvalError(null);
        })
        .catch((e) => {
          setEvalSummary(null);
          setEvalError(
            e instanceof Error ? e.message : "Failed to fetch evaluation summary."
          );
        });
    }
  }, [activePage, authState]);

  const handleLoginSubmit = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!loginUser.trim() || !loginPass) return;
    setBusy(true);
    setErrorMsg(null);
    setOpsCredentials(loginUser.trim(), loginPass);
    setLoginPass("");
    await loadOpsData(true);
    setBusy(false);
  };

  const handleSignOut = () => {
    clearOpsCredentials();
    setAuthState("signed_out");
    setAuthDetail(null);
    setMetrics(null);
    setConversations([]);
    setAllConversations([]);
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
  };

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
      setBanner(
        `Reminder pass complete: ${res.reminded} reminded, ${res.escalated} escalated to Human Ops.`
      );
      await loadOpsData();
      if (selectedId) await loadDetail(selectedId);
    } catch (err) {
      setErrorMsg(err instanceof Error ? err.message : "Reminder check failed.");
    } finally {
      setBusy(false);
    }
  };

  const handleCustomerReply = async (presetText?: string) => {
    const payloadText = (presetText ?? customerInput).trim();
    if (!selectedId || !payloadText || busy) return;
    setBusy(true);
    setErrorMsg(null);
    try {
      await api.simulateCustomerReply(selectedId, payloadText);
      if (!presetText) setCustomerInput("");
      await Promise.all([loadOpsData(), loadDetail(selectedId)]);
    } catch (err) {
      setErrorMsg(err instanceof Error ? err.message : "Failed to process customer reply.");
    } finally {
      setBusy(false);
    }
  };

  const handleTakeoverToggle = async () => {
    if (!detail || busy) return;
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
        return "Address update requires line 1, landmark, city, and a valid 6-digit pincode.";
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
        payload = { date: opsReattemptDate, slot: opsReattemptSlot, note: messageText };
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
      setErrorMsg(err instanceof Error ? err.message : "Operator action failed.");
    } finally {
      setBusy(false);
    }
  };

  const handleVoiceCall = async () => {
    if (!detail || busy) return;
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
      setErrorMsg(err instanceof Error ? err.message : "Simulated IVR preview failed.");
    } finally {
      setBusy(false);
    }
  };

  const handleApproveCandidate = async (id: number) => {
    setBusy(true);
    setErrorMsg(null);
    try {
      await api.approveCandidate(id);
      setPatterns(await api.listPatterns());
      setBanner("Pattern approved and activated in Gate 2.");
    } catch (err) {
      setErrorMsg(err instanceof Error ? err.message : "Pattern approval failed.");
    } finally {
      setBusy(false);
    }
  };

  const handleRejectCandidate = async (id: number) => {
    setBusy(true);
    setErrorMsg(null);
    try {
      await api.rejectCandidate(id);
      setPatterns(await api.listPatterns());
      setBanner("Pattern candidate rejected.");
    } catch (err) {
      setErrorMsg(err instanceof Error ? err.message : "Pattern rejection failed.");
    } finally {
      setBusy(false);
    }
  };

  const handleCreatePattern = async (payload: {
    cue_tags: string[];
    language: string;
    intent: "reattempt" | "prepaid" | "rto";
    day_offset?: number;
    slot?: "morning" | "afternoon" | "evening";
    rto_reason?: string;
  }) => {
    setBusy(true);
    setErrorMsg(null);
    try {
      await api.createPattern(payload);
      setPatterns(await api.listPatterns());
      setBanner("Structured pattern saved to approved Knowledge Base.");
    } catch (err) {
      setErrorMsg(err instanceof Error ? err.message : "Pattern creation failed.");
    } finally {
      setBusy(false);
    }
  };

  const handleSaveBrand = async (brand: string, body: Omit<BrandPolicy, "brand">) => {
    setBusy(true);
    setErrorMsg(null);
    try {
      await api.saveBrand(brand, body);
      setBrands(await api.listBrands());
    } catch (err) {
      setErrorMsg(err instanceof Error ? err.message : "Failed to save brand policy.");
    } finally {
      setBusy(false);
    }
  };

  if (authState !== "authenticated") {
    return (
      <LoginPage
        authState={authState}
        authDetail={authDetail}
        username={loginUser}
        password={loginPass}
        submitting={busy}
        onUsernameChange={setLoginUser}
        onPasswordChange={setLoginPass}
        onSubmit={(e) => void handleLoginSubmit(e)}
        onRetryCheck={() => void loadOpsData(false)}
        themePreference={preference}
        onChangeTheme={setPreference}
        scopeNotice={GLOBAL_ADMIN_SCOPE_NOTICE}
      />
    );
  }

  return (
    <AppShell
      activePage={activePage}
      onSelectPage={setActivePage}
      runtimeStatus={runtimeStatus}
      lastRefreshedAt={lastRefreshedAt}
      refreshing={busy}
      onRefresh={() => {
        void loadOpsData();
        if (selectedId) void loadDetail(selectedId);
      }}
      onSignOut={handleSignOut}
      themePreference={preference}
      onChangeTheme={setPreference}
      scopeNotice={GLOBAL_ADMIN_SCOPE_NOTICE}
      headerActions={
        activePage === "ops" || activePage === "overview" ? (
          <button
            type="button"
            disabled={busy}
            onClick={() => void handleRunReminders()}
            className="inline-flex h-8 items-center gap-1.5 rounded-lg border border-slate-200 bg-white px-2.5 text-xs font-medium text-slate-700 transition hover:bg-slate-50 disabled:opacity-50 dark:border-slate-700 dark:bg-slate-800 dark:text-slate-200 dark:hover:bg-slate-700"
          >
            <Bell className="h-3.5 w-3.5 text-amber-600 dark:text-amber-400" />
            <span className="hidden sm:inline">Run Reminders</span>
          </button>
        ) : undefined
      }
    >
      {/* Persistent Alert / Info Banners */}
      {banner && (
        <div className="mb-3 flex items-center justify-between gap-2 rounded-xl border border-emerald-200 bg-emerald-50 px-3.5 py-2 text-xs text-emerald-900 dark:border-emerald-900/50 dark:bg-emerald-950/30 dark:text-emerald-200">
          <div className="flex items-center gap-2">
            <CheckCircle2 className="h-4 w-4 shrink-0 text-emerald-600 dark:text-emerald-400" />
            <span>{banner}</span>
          </div>
          <button
            type="button"
            onClick={() => setBanner(null)}
            aria-label="Dismiss notification"
            className="text-emerald-700 hover:text-emerald-900 dark:text-emerald-300"
          >
            <X className="h-3.5 w-3.5" />
          </button>
        </div>
      )}

      {errorMsg && (
        <div
          role="alert"
          className="mb-3 flex items-center justify-between gap-2 rounded-xl border border-red-200 bg-red-50 px-3.5 py-2 text-xs text-red-800 dark:border-red-900/60 dark:bg-red-950/30 dark:text-red-200"
        >
          <div className="flex items-center gap-2">
            <AlertCircle className="h-4 w-4 shrink-0 text-red-600 dark:text-red-400" />
            <span>{errorMsg}</span>
          </div>
          <button
            type="button"
            onClick={() => setErrorMsg(null)}
            aria-label="Dismiss error"
            className="text-red-700 hover:text-red-900 dark:text-red-300"
          >
            <X className="h-3.5 w-3.5" />
          </button>
        </div>
      )}

      {activePage === "overview" && (
        <OverviewPage
          metrics={metrics}
          allConversations={allConversations}
          actionedKpiTitle={ACTIONED_KPI_TITLE}
          onOpenShipment={(cid) => {
            setSelectedId(cid);
            setActivePage("ops");
          }}
          onNavigateEval={() => setActivePage("eval")}
        />
      )}

      {activePage === "ops" && (
        <LiveOperationsPage
          conversations={conversations}
          selectedId={selectedId}
          detail={detail}
          busy={busy}
          search={search}
          statusFilter={statusFilter}
          reasonFilter={reasonFilter}
          langFilter={langFilter}
          modeFilter={modeFilter}
          customerInput={customerInput}
          opsInput={opsInput}
          opsAction={opsAction}
          opsReattemptDate={opsReattemptDate}
          opsReattemptSlot={opsReattemptSlot}
          opsAddrLine1={opsAddrLine1}
          opsAddrLandmark={opsAddrLandmark}
          opsAddrCity={opsAddrCity}
          opsAddrPincode={opsAddrPincode}
          opsConfirmPending={opsConfirmPending}
          voicePreview={voicePreview}
          onSearchChange={setSearch}
          onStatusChange={setStatusFilter}
          onReasonChange={setReasonFilter}
          onLangChange={setLangFilter}
          onModeChange={setModeFilter}
          onSelectConversation={setSelectedId}
          onClearSelection={() => setSelectedId(null)}
          onBootstrapSandbox={() => void handleBootstrap()}
          onCustomerInputChange={setCustomerInput}
          onSendSimulatedCustomerReply={(t) => void handleCustomerReply(t)}
          onOpsInputChange={setOpsInput}
          onOpsActionChange={setOpsAction}
          onOpsReattemptDateChange={setOpsReattemptDate}
          onOpsReattemptSlotChange={setOpsReattemptSlot}
          onOpsAddrLine1Change={setOpsAddrLine1}
          onOpsAddrLandmarkChange={setOpsAddrLandmark}
          onOpsAddrCityChange={setOpsAddrCity}
          onOpsAddrPincodeChange={setOpsAddrPincode}
          onCancelOpsConfirm={() => setOpsConfirmPending(false)}
          onSendOpsMessage={(c) => void handleSendOpsMessage(c)}
          onTakeoverToggle={() => void handleTakeoverToggle()}
          onSimulateVoiceCall={() => void handleVoiceCall()}
        />
      )}

      {activePage === "intelligence" && (
        <AiIntelligencePage
          runtimeStatus={runtimeStatus}
          metrics={metrics}
          patterns={patterns}
          evalSummary={evalSummary}
        />
      )}

      {activePage === "patterns" && (
        <KnowledgeBasePage
          patterns={patterns}
          busy={busy}
          defaultCueTags={DEFAULT_CUE_TAGS}
          onApproveCandidate={handleApproveCandidate}
          onRejectCandidate={handleRejectCandidate}
          onCreatePattern={handleCreatePattern}
        />
      )}

      {activePage === "brands" && (
        <BrandPoliciesPage
          brands={brands}
          busy={busy}
          onSaveBrand={handleSaveBrand}
        />
      )}

      {activePage === "eval" && (
        <EvaluationLabPage evalSummary={evalSummary} evalError={evalError} />
      )}

      {activePage === "health" && (
        <SystemHealthPage
          authStatus={authStatusMeta}
          runtimeStatus={runtimeStatus}
          evalAvailable={evalSummary ? Boolean(evalSummary.eval_report) : evalError ? false : null}
          scopeNotice={GLOBAL_ADMIN_SCOPE_NOTICE}
        />
      )}
    </AppShell>
  );
}
