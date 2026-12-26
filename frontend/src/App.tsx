import type { CustomerSelection } from "./types";
import React, { useCallback, useEffect, useRef, useState } from "react";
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
  IntegrationsHealthResponse,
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
import {
  DEMO_EVAL_SUMMARY,
  DEMO_INTEGRATIONS_HEALTH,
  DEMO_RUNTIME_STATUS,
  INITIAL_DEMO_BRANDS,
  INITIAL_DEMO_PATTERNS,
} from "./data/demoData";
import { getIstDatePlusDays } from "./utils/labels";
import type { DemoSessionSnapshot } from "./types";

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

const DEMO_SESSION_STORAGE_KEY = "resqflow_demo_session_id";

export default function App() {
  const { preference, setPreference } = useTheme();
  const [activePage, setActivePage] = useState<NavSection>("overview");

  const [authState, setAuthState] = useState<LoginAuthState>("checking");
  const [demoMode, setDemoMode] = useState(false);
  const [demoSessionId, setDemoSessionId] = useState<string | null>(null);
  const [demoSummaries, setDemoSummaries] = useState<ConversationSummary[]>([]);
  const [demoDetails, setDemoDetails] = useState<Record<string, ConversationDetail>>({});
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
  const [debouncedSearch, setDebouncedSearch] = useState("");
  const [statusFilter, setStatusFilter] = useState("");
  const [reasonFilter, setReasonFilter] = useState("");
  const [langFilter, setLangFilter] = useState("");
  const [modeFilter, setModeFilter] = useState("");

  const [opsInput, setOpsInput] = useState("");
  const [opsAction, setOpsAction] = useState("");
  const [draftDate, setOpsReattemptDate] = useState(() => {
    const day = getIstDatePlusDays(1);
    return new Date(day).getUTCDay() === 0 ? getIstDatePlusDays(2) : day;
  });
  const [draftSlot, setOpsReattemptSlot] = useState<"morning" | "afternoon" | "evening">(
    "morning"
  );
  const opsReattemptDate = detail?.conversation.retry_slot?.date ?? draftDate;
  const opsReattemptSlot = detail?.conversation.retry_slot?.slot ?? draftSlot;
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
  const [integrationsHealth, setIntegrationsHealth] = useState<IntegrationsHealthResponse | null>(null);
  const [healthLoading, setHealthLoading] = useState(false);

  const [busy, setBusy] = useState(false);
  const [banner, setBanner] = useState<string | null>(null);
  const [errorMsg, setErrorMsg] = useState<string | null>(null);
  const [lastRefreshedAt, setLastRefreshedAt] = useState<string | null>(null);
  const [retryCooldownSeconds, setRetryCooldownSeconds] = useState(0);

  const opsAbortRef = useRef<AbortController | null>(null);
  const queueAbortRef = useRef<AbortController | null>(null);
  const detailAbortRef = useRef<AbortController | null>(null);
  const selectedIdRef = useRef<string | null>(selectedId);
  selectedIdRef.current = selectedId;
  const replyInFlightRef = useRef(false);
  const authStateRef = useRef<LoginAuthState>(authState);
  authStateRef.current = authState;
  const activeFiltersRef = useRef({
    search: debouncedSearch,
    status: statusFilter,
    reason_code: reasonFilter,
    language: langFilter,
    assigned_mode: modeFilter,
  });
  activeFiltersRef.current = {
    search: debouncedSearch,
    status: statusFilter,
    reason_code: reasonFilter,
    language: langFilter,
    assigned_mode: modeFilter,
  };

  useEffect(() => {
    const timer = window.setTimeout(() => setDebouncedSearch(search), 300);
    return () => window.clearTimeout(timer);
  }, [search]);

  useEffect(() => {
    if (retryCooldownSeconds <= 0) return;
    const timer = window.setTimeout(
      () => setRetryCooldownSeconds((prev) => Math.max(prev - 1, 0)),
      1000
    );
    return () => window.clearTimeout(timer);
  }, [retryCooldownSeconds]);

  const filterDemoList = useCallback(
    (source: ConversationSummary[]) => {
      const q = search.trim().toLowerCase();
      return source.filter((item) => {
        if (
          q &&
          !item.awb.toLowerCase().includes(q) &&
          !(item.brand ?? "").toLowerCase().includes(q) &&
          !(item.city ?? "").toLowerCase().includes(q) &&
          !(item.pincode ?? "").toLowerCase().includes(q) &&
          !(item.last_message_preview ?? "").toLowerCase().includes(q)
        ) {
          return false;
        }
        if (statusFilter && item.state !== statusFilter) return false;
        if (reasonFilter && item.reason_code !== reasonFilter) return false;
        if (langFilter && item.language !== langFilter) return false;
        if (modeFilter && item.assigned_mode !== modeFilter) return false;
        return true;
      });
    },
    [search, statusFilter, reasonFilter, langFilter, modeFilter]
  );

  const loadFilteredQueue = useCallback(
    async (opts?: { activeDemo?: boolean }) => {
      if (opts?.activeDemo ?? demoMode) {
        const filteredList = filterDemoList(demoSummaries);
        setConversations(filteredList);
        setSelectedId((prev) => {
          if (prev && filteredList.some((c) => c.id === prev)) return prev;
          return filteredList.length > 0 ? filteredList[0].id : null;
        });
        return;
      }
      if (authStateRef.current !== "authenticated") return;
      queueAbortRef.current?.abort();
      const ctrl = new AbortController();
      queueAbortRef.current = ctrl;
      try {
        const filteredList = await api.listConversations(
          {
            search: debouncedSearch,
            status: statusFilter,
            reason_code: reasonFilter,
            language: langFilter,
            assigned_mode: modeFilter,
          },
          ctrl.signal
        );
        setConversations(filteredList);
        setSelectedId((prev) => {
          if (prev && filteredList.some((c) => c.id === prev)) return prev;
          return filteredList.length > 0 ? filteredList[0].id : null;
        });
      } catch (err) {
        if (err instanceof DOMException && err.name === "AbortError") return;
        setErrorMsg(
          err instanceof Error ? err.message : "Service temporarily busy filtering queue."
        );
      }
    },
    [demoMode, demoSummaries, filterDemoList]
  );

  const applyDemoSnapshot = useCallback(
    (snap: DemoSessionSnapshot, preferredSelectedId?: string | null) => {
      setDemoSessionId(snap.session_id);
      try {
        window.sessionStorage.setItem(DEMO_SESSION_STORAGE_KEY, snap.session_id);
      } catch {
        // ignore storage restrictions
      }
      setDemoSummaries(snap.conversations);
      setDemoDetails(snap.details);
      setMetrics(snap.metrics);
      setAllConversations(snap.conversations);
      const filteredList = filterDemoList(snap.conversations);
      setConversations(filteredList);
      setSelectedId((prev) => {
        const target = preferredSelectedId ?? prev;
        if (target && snap.details[target]) {
          setDetail(snap.details[target]);
          return target;
        }
        const firstId = filteredList[0]?.id ?? snap.conversations[0]?.id ?? null;
        setDetail(firstId ? snap.details[firstId] ?? null : null);
        return firstId;
      });
      setLastRefreshedAt(
        new Date().toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" })
      );
    },
    [filterDemoList]
  );

  const loadOpsData = useCallback(
    async (fromLoginSubmit = false, bypassDemo = false) => {
      if (demoMode && !bypassDemo) {
        const filteredList = filterDemoList(demoSummaries);
        setAuthState("authenticated");
        setAuthDetail(null);
        setRuntimeStatus(DEMO_RUNTIME_STATUS);
        setIntegrationsHealth(DEMO_INTEGRATIONS_HEALTH);
        setConversations(filteredList);
        setAllConversations(demoSummaries);
        setSelectedId((prev) => {
          if (prev && filteredList.some((c) => c.id === prev)) return prev;
          return filteredList.length > 0 ? filteredList[0].id : null;
        });
        setLastRefreshedAt(
          new Date().toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" })
        );
        return;
      }
      if (!fromLoginSubmit && typeof document !== "undefined" && document.hidden) {
        return;
      }
      opsAbortRef.current?.abort();
      const ctrl = new AbortController();
      opsAbortRef.current = ctrl;
      try {
        const authStatus = await api.getOpsAuthStatus(ctrl.signal);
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
          let savedDemoSid: string | null = null;
          if (!bypassDemo) {
            try {
              savedDemoSid = window.sessionStorage.getItem(DEMO_SESSION_STORAGE_KEY);
            } catch {
              savedDemoSid = null;
            }
          }
          if (savedDemoSid) {
            try {
              const snap = await api.getDemoSession(savedDemoSid);
              setDemoMode(true);
              setAuthState("authenticated");
              setAuthStatusMeta({ ops_auth_configured: true, app_env: "isolated_demo" });
              setAuthDetail(null);
              setRuntimeStatus(DEMO_RUNTIME_STATUS);
              setIntegrationsHealth(DEMO_INTEGRATIONS_HEALTH);
              setPatterns(structuredClone(INITIAL_DEMO_PATTERNS));
              setBrands(structuredClone(INITIAL_DEMO_BRANDS));
              setEvalSummary(structuredClone(DEMO_EVAL_SUMMARY));
              setEvalError(null);
              applyDemoSnapshot(snap, snap.conversations[0]?.id ?? null);
              return;
            } catch {
              try {
                window.sessionStorage.removeItem(DEMO_SESSION_STORAGE_KEY);
              } catch {
                // ignore storage errors
              }
            }
          }
          setAuthState("signed_out");
          setAuthDetail(null);
          return;
        }

        const curFilters = activeFiltersRef.current;
        const hasActiveFilters = Boolean(
          curFilters.search ||
            curFilters.status ||
            curFilters.reason_code ||
            curFilters.language ||
            curFilters.assigned_mode
        );

        const [m, filteredList, rt, unfilteredList] = await Promise.all([
          api.getMetrics(ctrl.signal),
          api.listConversations(curFilters, ctrl.signal),
          api.getRuntimeStatus(ctrl.signal),
          hasActiveFilters ? api.listConversations({}, ctrl.signal) : Promise.resolve(null),
        ]);

        setAuthState("authenticated");
        setAuthDetail(null);
        setRetryCooldownSeconds(0);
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
        if (err instanceof DOMException && err.name === "AbortError") {
          return;
        }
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
        // Preserve already-loaded dashboard data on transient 429/503/timeout failures.
        if (
          authStateRef.current === "authenticated" &&
          !fromLoginSubmit &&
          err instanceof ApiError &&
          (err.status === 429 || err.status === 503 || err.isTimeout || err.status === 0)
        ) {
          setErrorMsg(err.message);
          return;
        }
        if (err instanceof ApiError && err.status === 503) {
          clearOpsCredentials();
          setAuthState("missing_config");
          setAuthDetail(err.message);
          return;
        }
        if (err instanceof ApiError && err.isRateLimited) {
          setRetryCooldownSeconds(err.retryAfterSeconds ?? 15);
        }
        setAuthState("server_error");
        setAuthDetail(err instanceof Error ? err.message : "Failed to load console data.");
      }
    },
    [demoMode, demoSummaries, filterDemoList]
  );

  const loadDetail = useCallback(
    async (id: string | null) => {
      if (!id) {
        setDetail(null);
        return;
      }
      if (demoMode) {
        const found = demoDetails[id] ?? null;
        setDetail(found ? structuredClone(found) : null);
        return;
      }
      detailAbortRef.current?.abort();
      const ctrl = new AbortController();
      detailAbortRef.current = ctrl;
      try {
        const d = await api.getConversation(id, ctrl.signal);
        setDetail(d);
      } catch (err) {
        if (err instanceof DOMException && err.name === "AbortError") return;
        setErrorMsg(err instanceof Error ? err.message : "Failed to load conversation.");
      }
    },
    [demoMode, demoDetails]
  );

  const loadIntegrationsHealth = useCallback(async () => {
    if (demoMode) {
      setIntegrationsHealth({
        ...DEMO_INTEGRATIONS_HEALTH,
        checked_at: new Date().toISOString(),
      });
      return;
    }
    if (authStateRef.current !== "authenticated") return;
    setHealthLoading(true);
    try {
      const h = await api.getIntegrationsHealth();
      setIntegrationsHealth(h);
    } catch (err) {
      setErrorMsg(
        err instanceof Error ? err.message : "Failed to check integration health."
      );
    } finally {
      setHealthLoading(false);
    }
  }, [demoMode]);

  useEffect(() => {
    void loadOpsData(false);
    return () => opsAbortRef.current?.abort();
  }, [loadOpsData]);

  useEffect(() => {
    if (authState !== "authenticated") return;
    void loadFilteredQueue();
    return () => queueAbortRef.current?.abort();
  }, [authState, loadFilteredQueue]);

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
    if (authState !== "authenticated" || demoMode) return;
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
    if (activePage === "health") {
      void loadIntegrationsHealth();
    }
  }, [activePage, authState, demoMode, loadIntegrationsHealth]);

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

  const handleEnterDemo = async () => {
    clearOpsCredentials();
    setBusy(true);
    setErrorMsg(null);
    try {
      let existingSid: string | null = null;
      try {
        existingSid = window.sessionStorage.getItem(DEMO_SESSION_STORAGE_KEY);
      } catch {
        existingSid = null;
      }
      let snap: DemoSessionSnapshot;
      if (existingSid) {
        try {
          snap = await api.getDemoSession(existingSid);
        } catch {
          snap = await api.createDemoSession();
        }
      } else {
        snap = await api.createDemoSession();
      }
      setDemoMode(true);
      setAuthState("authenticated");
      setAuthStatusMeta({
        ops_auth_configured: true,
        app_env: "isolated_demo",
      });
      setAuthDetail(null);
      setRuntimeStatus(DEMO_RUNTIME_STATUS);
      setIntegrationsHealth(DEMO_INTEGRATIONS_HEALTH);
      setPatterns(structuredClone(INITIAL_DEMO_PATTERNS));
      setBrands(structuredClone(INITIAL_DEMO_BRANDS));
      setEvalSummary(structuredClone(DEMO_EVAL_SUMMARY));
      setEvalError(null);
      setActivePage("overview");
      setSearch("");
      setStatusFilter("");
      setReasonFilter("");
      setLangFilter("");
      setModeFilter("");
      applyDemoSnapshot(snap, snap.conversations[0]?.id ?? null);
      setBanner(
        "Connected to isolated Sandbox Demo session (shared Python V2 core engine, zero prod DB writes or live TMS calls)."
      );
    } catch (err) {
      setErrorMsg(
        err instanceof Error
          ? `Shared demo backend unavailable: ${err.message}`
          : "Shared demo backend unavailable. Please retry shortly."
      );
    } finally {
      setBusy(false);
    }
  };

  const handleResetDemo = async () => {
    if (!demoMode) return;
    setBusy(true);
    setErrorMsg(null);
    try {
      let snap: DemoSessionSnapshot;
      if (demoSessionId) {
        try {
          snap = await api.resetDemoSession(demoSessionId);
        } catch {
          snap = await api.createDemoSession();
        }
      } else {
        snap = await api.createDemoSession();
      }
      applyDemoSnapshot(snap, selectedId);
      setPatterns(structuredClone(INITIAL_DEMO_PATTERNS));
      setBrands(structuredClone(INITIAL_DEMO_BRANDS));
      setOpsInput("");
      setBanner("Demo state reset cleanly to initial synthetic shipments.");
    } catch (err) {
      setErrorMsg(err instanceof Error ? err.message : "Failed to reset demo session.");
    } finally {
      setBusy(false);
    }
  };

  const handleSignOut = () => {
    clearOpsCredentials();
    setDemoMode(false);
    setDemoSessionId(null);
    try {
      window.sessionStorage.removeItem(DEMO_SESSION_STORAGE_KEY);
    } catch {
      // ignore storage errors
    }
    setDemoSummaries([]);
    setDemoDetails({});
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
    setIntegrationsHealth(null);
    setBanner(null);
    setErrorMsg(null);
    setOpsAction("");
    setOpsConfirmPending(false);
    void loadOpsData(false, true);
  };

  const handleBootstrap = async () => {
    if (demoMode) {
      setBanner(
        "Demo Mode uses preloaded synthetic shipments (DEMOAWB00001–DEMOAWB00004). Live TMS bootstrap is disabled."
      );
      return;
    }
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
    if (demoMode) {
      setBanner(
        "Demo simulation: 0 live reminders sent. In production, reminders only dispatch when an enabled scheduler triggers /api/maintenance/tick."
      );
      return;
    }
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

  const handleCustomerReply = async (selection: CustomerSelection) => {
    const targetId = selectedIdRef.current;
    if (!targetId || busy || replyInFlightRef.current) return;
    replyInFlightRef.current = true;
    setBusy(true);
    setErrorMsg(null);
    try {
      if (demoMode) {
        const activeSid = demoSessionId;
        if (!activeSid) {
          const fresh = await api.createDemoSession();
          applyDemoSnapshot(fresh, selectedIdRef.current);
          setBanner("Review the new demo session before sending.");
          return;
        }
        let res;
        try {
          res = await api.sendDemoCustomerReply(activeSid, targetId, selection);
        } catch (innerErr) {
          if (innerErr instanceof ApiError && innerErr.status === 404) {
            const recreated = await api.createDemoSession();
            applyDemoSnapshot(recreated, selectedIdRef.current);
            setBanner("Demo session expired. Review the new conversation before sending again.");
            return;
          } else {
            throw innerErr;
          }
        }
        const stillSelected = selectedIdRef.current === targetId;
        applyDemoSnapshot(res.snapshot, selectedIdRef.current ?? targetId);
        if (stillSelected) {
          if (res.decision_intent === "opted_out_suppressed") {
            setBanner("Customer is opted out (STOP); outbound automation suppressed.");
          } else if (res.decision_intent === "human_mode_logged") {
            setBanner("Human Takeover active — AI auto-reply suppressed cleanly.");
          }
        }
        return;
      }

      await api.simulateCustomerReply(targetId, selection);
      await loadOpsData();
      const currentAfterRefresh = selectedIdRef.current;
      if (currentAfterRefresh) {
        await loadDetail(currentAfterRefresh);
      }
    } catch (err) {
      if (err instanceof ApiError && err.status === 409) {
        if (demoMode && demoSessionId) {
          try {
            const refreshed = await api.getDemoSession(demoSessionId);
            applyDemoSnapshot(refreshed, selectedIdRef.current);
          } catch (refreshErr) {
            if (refreshErr instanceof ApiError && refreshErr.status === 404) {
              const recreated = await api.createDemoSession();
              applyDemoSnapshot(recreated, selectedIdRef.current);
            }
          }
        } else if (!demoMode) {
          try {
            await loadOpsData();
            if (selectedIdRef.current) {
              await loadDetail(selectedIdRef.current);
            }
          } catch {
            // Preserve the conflict message if background refresh fails.
          }
        }
      }
      setErrorMsg(
        err instanceof Error
          ? err.message
          : demoMode
          ? "Failed to process demo customer reply."
          : "Failed to process customer reply."
      );
    } finally {
      replyInFlightRef.current = false;
      setBusy(false);
    }
  };

  const handleTakeoverToggle = async () => {
    if (!detail || busy) return;
    if (demoMode) {
      if (!demoSessionId) return;
      setBusy(true);
      setErrorMsg(null);
      try {
        const snap =
          detail.conversation.assigned_mode === "human"
            ? await api.demoRelease(demoSessionId, detail.conversation.id)
            : await api.demoTakeover(demoSessionId, detail.conversation.id);
        applyDemoSnapshot(snap, detail.conversation.id);
      } catch (err) {
        setErrorMsg(err instanceof Error ? err.message : "Demo takeover update failed.");
      } finally {
        setBusy(false);
      }
      return;
    }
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
    if (demoMode) {
      if (!demoSessionId) return;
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
        const snap = await api.demoOperatorMessage(
          demoSessionId,
          detail.conversation.id,
          messageText,
          opsAction || undefined,
          Object.keys(payload).length > 0 ? payload : undefined
        );
        applyDemoSnapshot(snap, detail.conversation.id);
        setOpsInput("");
        setOpsAction("");
        setOpsConfirmPending(false);
        setOpsAddrLine1("");
        setOpsAddrLandmark("");
        setOpsAddrCity("");
        setOpsAddrPincode("");
        setBanner("Demo operator action executed through isolated session ledger (no live TMS write).");
      } catch (err) {
        setErrorMsg(err instanceof Error ? err.message : "Demo operator action failed.");
      } finally {
        setBusy(false);
      }
      return;
    }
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
    if (demoMode) {
      if (!demoSessionId) return;
      setBusy(true);
      setErrorMsg(null);
      try {
        const res = await api.demoVoiceCall(demoSessionId, detail.conversation.id);
        setVoicePreview(res);
        if ("speechSynthesis" in window) {
          window.speechSynthesis.cancel();
          const utter = new SpeechSynthesisUtterance(res.ivr_script);
          utter.lang = res.language === "hi" ? "hi-IN" : res.language === "ta" ? "ta-IN" : "en-IN";
          window.speechSynthesis.speak(utter);
        }
      } catch (err) {
        setErrorMsg(err instanceof Error ? err.message : "Demo IVR preview failed.");
      } finally {
        setBusy(false);
      }
      return;
    }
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
    if (demoMode) {
      const target = patterns.candidates.find((c) => c.id === id);
      if (!target) return;
      setPatterns((prev) => ({
        ...prev,
        candidates: prev.candidates.map((c) =>
          c.id === id ? { ...c, status: "approved", reviewed_by: "demo_reviewer" } : c
        ),
        approved: [
          ...prev.approved,
          {
            id: Date.now(),
            pattern_text: target.proposed_pattern,
            language: target.language,
            intent: target.proposed_intent,
            slots: target.slots,
            approved_by: "demo_reviewer",
            usage_count: 0,
            is_active: true,
          },
        ],
      }));
      setBanner("Demo Mode: Candidate approved in local browser state only.");
      return;
    }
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
    if (demoMode) {
      setPatterns((prev) => ({
        ...prev,
        candidates: prev.candidates.map((c) =>
          c.id === id ? { ...c, status: "rejected", reviewed_by: "demo_reviewer" } : c
        ),
      }));
      setBanner("Demo Mode: Candidate rejected in local browser state only.");
      return;
    }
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
    if (demoMode) {
      setPatterns((prev) => ({
        ...prev,
        approved: [
          ...prev.approved,
          {
            id: Date.now(),
            pattern_text: `cues ${payload.language} ${payload.cue_tags.join(" ")}`,
            language: payload.language,
            intent: payload.intent,
            slots: {
              cue_tags: payload.cue_tags,
              day_offset: payload.day_offset ?? 1,
              slot: payload.slot ?? "morning",
              ...(payload.rto_reason ? { rto_reason: payload.rto_reason } : {}),
            },
            approved_by: "demo_reviewer",
            usage_count: 0,
            is_active: true,
          },
        ],
      }));
      setBanner("Demo Mode: Structured pattern saved in local browser state only.");
      return;
    }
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

  const handleTogglePatternActive = async (id: number, nextActive: boolean) => {
    if (demoMode) {
      setPatterns((prev) => ({
        ...prev,
        approved: prev.approved.map((p) => (p.id === id ? { ...p, is_active: nextActive } : p)),
      }));
      setBanner(
        `Demo Mode: Pattern ${nextActive ? "reactivated" : "deactivated"} in local browser state only.`
      );
      return;
    }
    setBusy(true);
    setErrorMsg(null);
    try {
      if (nextActive) {
        await api.activatePattern(id);
      } else {
        await api.deactivatePattern(id);
      }
      setPatterns(await api.listPatterns());
      setBanner(`Gate 2 pattern ${nextActive ? "reactivated" : "deactivated"}.`);
    } catch (err) {
      setErrorMsg(err instanceof Error ? err.message : "Failed to update pattern state.");
    } finally {
      setBusy(false);
    }
  };

  const handleSaveBrand = async (brand: string, body: Omit<BrandPolicy, "brand">) => {
    if (demoMode) {
      setBrands((prev) => {
        const exists = prev.some((b) => b.brand === brand);
        if (exists) return prev.map((b) => (b.brand === brand ? { brand, ...body } : b));
        return [...prev, { brand, ...body }];
      });
      setBanner("Demo Mode: Brand policy saved in local browser state only.");
      return;
    }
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
        retryCooldownSeconds={retryCooldownSeconds}
        onExploreDemo={handleEnterDemo}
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
        if (activePage === "health") void loadIntegrationsHealth();
      }}
      onSignOut={handleSignOut}
      demoMode={demoMode}
      lockViewportHeight={activePage === "ops"}
      themePreference={preference}
      onChangeTheme={setPreference}
      scopeNotice={
        demoMode
          ? "Isolated Browser Demo Mode · Synthetic Showcase Data (No Live Database, Gemini, or TMS Access)."
          : GLOBAL_ADMIN_SCOPE_NOTICE
      }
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
      {/* Persistent Sandbox Demo Notice Banner */}
      {demoMode && (
        <div
          role="status"
          data-testid="demo-mode-banner"
          className="mb-2.5 flex shrink-0 flex-wrap items-center justify-between gap-2 rounded-xl border border-indigo-200 bg-indigo-50 px-3.5 py-2 text-xs text-indigo-950 dark:border-indigo-900/60 dark:bg-indigo-950/35 dark:text-indigo-200"
        >
          <span>
            <strong>Isolated Sandbox Demo Mode:</strong>{" "}
            <span className="hidden sm:inline">
              Viewing synthetic shipments (<code>DEMOAWB00001–06</code>) powered by the shared
              Python V2 conversation engine (<code>/api/demo</code>) — zero live TMS writes, Gemini
              API calls, or production database reads.
            </span>
            <span className="sm:hidden">Synthetic data only (no live writes).</span>
          </span>
          <div className="flex items-center gap-2">
            <button
              type="button"
              onClick={handleResetDemo}
              className="rounded-md border border-indigo-300 bg-white px-2.5 py-1 text-[11px] font-semibold text-indigo-800 transition hover:bg-indigo-100 dark:border-indigo-700 dark:bg-indigo-900/60 dark:text-indigo-100"
            >
              Reset Demo
            </button>
            <button
              type="button"
              onClick={handleSignOut}
              className="rounded-md border border-indigo-300 bg-white px-2.5 py-1 text-[11px] font-semibold text-indigo-800 transition hover:bg-indigo-100 dark:border-indigo-700 dark:bg-indigo-900/60 dark:text-indigo-100"
            >
              Exit Demo
            </button>
          </div>
        </div>
      )}

      {/* Persistent Alert / Info Banners */}
      {banner && (
        <div className="mb-2.5 flex shrink-0 items-center justify-between gap-2 rounded-xl border border-emerald-200 bg-emerald-50 px-3.5 py-2 text-xs text-emerald-900 dark:border-emerald-900/50 dark:bg-emerald-950/30 dark:text-emerald-200">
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
          className="mb-2.5 flex shrink-0 items-center justify-between gap-2 rounded-xl border border-red-200 bg-red-50 px-3.5 py-2 text-xs text-red-800 dark:border-red-900/60 dark:bg-red-950/30 dark:text-red-200"
        >
          <div className="flex min-w-0 items-center gap-2">
            <AlertCircle className="h-4 w-4 shrink-0 text-red-600 dark:text-red-400" />
            <span className="truncate">{errorMsg}</span>
          </div>
          <div className="flex shrink-0 items-center gap-2">
            <button
              type="button"
              onClick={() => setErrorMsg(null)}
              aria-label="Dismiss error"
              className="text-red-700 hover:text-red-900 dark:text-red-300"
            >
              <X className="h-3.5 w-3.5" />
            </button>
          </div>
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
          showBootstrap={!demoMode && allConversations.length === 0 && !busy && !detail}
          conversations={conversations}
          selectedId={selectedId}
          detail={detail}
          busy={busy}
          search={search}
          statusFilter={statusFilter}
          reasonFilter={reasonFilter}
          langFilter={langFilter}
          modeFilter={modeFilter}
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
          onSendSimulatedCustomerReply={(t) => {
            if (detail?.conversation.id === selectedIdRef.current) void handleCustomerReply(t);
          }}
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
          onTogglePatternActive={handleTogglePatternActive}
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
          integrationsHealth={integrationsHealth}
          healthLoading={healthLoading}
          onRefreshHealth={() => void loadIntegrationsHealth()}
          evalAvailable={evalSummary ? Boolean(evalSummary.eval_report) : evalError ? false : null}
          scopeNotice={GLOBAL_ADMIN_SCOPE_NOTICE}
        />
      )}
    </AppShell>
  );
}
