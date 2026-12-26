import type { CustomerSelection } from "./types";
import type {
  BrandPolicy,
  ConversationDetail,
  ConversationSummary,
  DemoSessionSnapshot,
  EvalSummaryResponse,
  IntegrationsHealthResponse,
  OpsAuthStatus,
  OpsMetrics,
  PatternListResponse,
  RuntimeStatusResponse,
  VoiceCallResult,
} from "./types";

const OPS_AUTH_STORAGE_KEY = "resqflow_ops_basic_auth";
const DEFAULT_REQUEST_TIMEOUT_MS = 15000;
const MAX_SAFE_GET_RETRIES = 2;
const MAX_RETRY_DELAY_MS = 10000;

export class ApiError extends Error {
  status: number;
  retryAfterSeconds: number | null;
  isRateLimited: boolean;
  isTimeout: boolean;

  constructor(
    status: number,
    message: string,
    opts?: {
      retryAfterSeconds?: number | null;
      isTimeout?: boolean;
    }
  ) {
    super(message);
    this.status = status;
    this.retryAfterSeconds = opts?.retryAfterSeconds ?? null;
    this.isRateLimited = status === 429;
    this.isTimeout = Boolean(opts?.isTimeout);
  }
}

export function parseRetryAfterHeader(raw: string | null): number | null {
  if (!raw) return null;
  const trimmed = raw.trim();
  if (/^\d+$/.test(trimmed)) {
    const secs = Number.parseInt(trimmed, 10);
    return Number.isFinite(secs) && secs >= 0 ? Math.min(secs, 300) : null;
  }
  const dateMs = Date.parse(trimmed);
  if (Number.isFinite(dateMs)) {
    const diffSec = Math.ceil((dateMs - Date.now()) / 1000);
    return Math.min(Math.max(diffSec, 1), 300);
  }
  return null;
}

function formatReadableError(
  status: number,
  rawDetail: string | null,
  retryAfterSeconds: number | null
): string {
  if (status === 429) {
    return retryAfterSeconds !== null && retryAfterSeconds > 0
      ? `Service temporarily busy. Please retry in ${retryAfterSeconds}s.`
      : "Service temporarily busy. Please retry shortly.";
  }
  if (status === 503) {
    if (rawDetail && /not configured|maintenance/i.test(rawDetail)) {
      return rawDetail;
    }
    return "Service temporarily busy or starting up. Please retry shortly.";
  }
  if (status === 504) {
    return "Upstream request timed out. Please retry shortly.";
  }
  if (status === 401) {
    return "Invalid operations credentials or session expired.";
  }
  return rawDetail || `Request failed (HTTP ${status}).`;
}

function sleepWithSignal(ms: number, signal?: AbortSignal): Promise<void> {
  if (ms <= 0) return Promise.resolve();
  return new Promise((resolve, reject) => {
    if (signal?.aborted) {
      reject(new DOMException("Aborted", "AbortError"));
      return;
    }
    const timer = window.setTimeout(() => {
      signal?.removeEventListener("abort", onAbort);
      resolve();
    }, ms);
    const onAbort = () => {
      window.clearTimeout(timer);
      reject(new DOMException("Aborted", "AbortError"));
    };
    signal?.addEventListener("abort", onAbort, { once: true });
  });
}

function computeJitteredBackoffMs(attempt: number, retryAfterSec: number | null): number {
  if (retryAfterSec !== null && retryAfterSec > 0) {
    return Math.min(retryAfterSec * 1000, MAX_RETRY_DELAY_MS);
  }
  const base = Math.min(600 * 2 ** attempt, MAX_RETRY_DELAY_MS);
  const jitter = Math.floor(Math.random() * 250);
  return Math.min(base + jitter, MAX_RETRY_DELAY_MS);
}

function getOpsAuthHeader(): string | null {
  try {
    return window.sessionStorage.getItem(OPS_AUTH_STORAGE_KEY);
  } catch {
    return null;
  }
}

export function setOpsCredentials(username: string, password: string): void {
  const token = window.btoa(unescape(encodeURIComponent(`${username}:${password}`)));
  try {
    window.sessionStorage.setItem(OPS_AUTH_STORAGE_KEY, `Basic ${token}`);
  } catch {
    // ignore storage failures
  }
}

export function clearOpsCredentials(): void {
  try {
    window.sessionStorage.removeItem(OPS_AUTH_STORAGE_KEY);
  } catch {
    // ignore storage failures
  }
}

export function hasOpsCredentials(): boolean {
  return Boolean(getOpsAuthHeader());
}

const _inflightGetRequests = new Map<string, Promise<unknown>>();

export function resetInflightGetCacheForTests(): void {
  _inflightGetRequests.clear();
}

async function executeFetchWithTimeout(
  url: string,
  init: RequestInit,
  timeoutMs: number,
  externalSignal?: AbortSignal
): Promise<Response> {
  const controller = new AbortController();
  let timedOut = false;

  const onExternalAbort = () => controller.abort();
  if (externalSignal) {
    if (externalSignal.aborted) {
      throw new DOMException("Aborted", "AbortError");
    }
    externalSignal.addEventListener("abort", onExternalAbort, { once: true });
  }

  const timer = window.setTimeout(() => {
    timedOut = true;
    controller.abort();
  }, timeoutMs);

  try {
    return await fetch(url, {
      credentials: "omit",
      ...init,
      signal: controller.signal,
    });
  } catch (err) {
    if (timedOut) {
      throw new ApiError(504, "Request timed out. Please retry shortly.", { isTimeout: true });
    }
    throw err;
  } finally {
    window.clearTimeout(timer);
    externalSignal?.removeEventListener("abort", onExternalAbort);
  }
}

async function requestJson<T>(
  url: string,
  init?: RequestInit & { timeoutMs?: number }
): Promise<T> {
  const method = (init?.method || "GET").toUpperCase();
  const isSafeGet = method === "GET";
  const headers = new Headers(init?.headers || {});
  if (!headers.has("Content-Type")) {
    headers.set("Content-Type", "application/json");
  }
  const auth = url.startsWith("/api/ops") || url.startsWith("/api/chat") ? getOpsAuthHeader() : null;
  if (auth) {
    headers.set("Authorization", auth);
  }

  const runRequest = async (): Promise<T> => {
    // Only retry strictly safe GET calls on 429/503; never blind-retry POST/PUT writes.
    const maxAttempts = isSafeGet ? MAX_SAFE_GET_RETRIES + 1 : 1;
    const timeoutMs = init?.timeoutMs ?? DEFAULT_REQUEST_TIMEOUT_MS;

    for (let attempt = 0; attempt < maxAttempts; attempt++) {
      let res: Response;
      try {
        res = await executeFetchWithTimeout(
          url,
          { ...init, method, headers },
          timeoutMs,
          init?.signal ?? undefined
        );
      } catch (err) {
        if (err instanceof DOMException && err.name === "AbortError") {
          throw err;
        }
        if (err instanceof ApiError) {
          if (isSafeGet && attempt + 1 < maxAttempts) {
            await sleepWithSignal(computeJitteredBackoffMs(attempt, null), init?.signal ?? undefined);
            continue;
          }
          throw err;
        }
        if (isSafeGet && attempt + 1 < maxAttempts) {
          await sleepWithSignal(computeJitteredBackoffMs(attempt, null), init?.signal ?? undefined);
          continue;
        }
        throw new ApiError(0, "Network error communicating with operations API.");
      }

      if (res.ok) {
        return (await res.json()) as T;
      }

      const retryAfterSec = parseRetryAfterHeader(res.headers.get("Retry-After"));
      let rawDetail: string | null = null;
      try {
        const body = await res.json();
        if (body?.detail) rawDetail = String(body.detail);
      } catch {
        // ignore non-json errors
      }

      const shouldRetry = isSafeGet && (res.status === 429 || res.status === 503) && attempt + 1 < maxAttempts;
      if (shouldRetry) {
        const waitMs = computeJitteredBackoffMs(attempt, retryAfterSec);
        await sleepWithSignal(waitMs, init?.signal ?? undefined);
        continue;
      }

      throw new ApiError(
        res.status,
        formatReadableError(res.status, rawDetail, retryAfterSec),
        { retryAfterSeconds: retryAfterSec }
      );
    }

    throw new ApiError(503, "Service temporarily busy. Please retry shortly.");
  };

  if (isSafeGet && !init?.signal) {
    const dedupeKey = `${url}::${auth ? "auth" : "anon"}`;
    const existing = _inflightGetRequests.get(dedupeKey) as Promise<T> | undefined;
    if (existing) {
      return existing;
    }
    const pending = runRequest().finally(() => {
      _inflightGetRequests.delete(dedupeKey);
    });
    _inflightGetRequests.set(dedupeKey, pending);
    return pending;
  }

  return runRequest();
}

function requestPublicJson<T>(
  url: string,
  init?: RequestInit & { timeoutMs?: number }
): Promise<T> {
  return requestJson<T>(url, init);
}

export const api = {
  getOpsAuthStatus: (signal?: AbortSignal) =>
    requestJson<OpsAuthStatus>("/api/auth/ops-status", { signal }),

  getRuntimeStatus: (signal?: AbortSignal) =>
    requestJson<RuntimeStatusResponse>("/api/ops/runtime-status", { signal }),

  getIntegrationsHealth: (signal?: AbortSignal) =>
    requestJson<IntegrationsHealthResponse>("/api/ops/integrations/health", { signal }),

  getMetrics: (signal?: AbortSignal) =>
    requestJson<OpsMetrics>("/api/ops/metrics", { signal }),

  listConversations: (params: Record<string, string>, signal?: AbortSignal) => {
    const qs = new URLSearchParams();
    Object.entries(params).forEach(([k, v]) => {
      if (v) qs.set(k, v);
    });
    const suffix = qs.toString() ? `?${qs.toString()}` : "";
    return requestJson<ConversationSummary[]>(`/api/ops/conversations${suffix}`, { signal });
  },

  getConversation: (id: string, signal?: AbortSignal) =>
    requestJson<ConversationDetail>(`/api/ops/conversations/${encodeURIComponent(id)}`, {
      signal,
    }),

  bootstrapSandbox: () =>
    requestJson<{
      status: string;
      tenant_key_masked: string;
      fetched_ndrs: number;
      created_shipments: number;
    }>("/api/ops/sandbox/bootstrap", { method: "POST" }),

  runReminders: () =>
    requestJson<{ reminded: number; escalated: number }>("/api/ops/reminders/run", {
      method: "POST",
    }),

  simulateCustomerReply: (id: string, selection: CustomerSelection) =>
    requestJson<{ messages: Array<{ text: string }> }>(
      `/api/chat/${encodeURIComponent(id)}/customer-reply`,
      { method: "POST", body: JSON.stringify({ selection }) }
    ),

  takeover: (id: string) =>
    requestJson(`/api/ops/conversations/${encodeURIComponent(id)}/takeover`, {
      method: "POST",
    }),

  release: (id: string) =>
    requestJson(`/api/ops/conversations/${encodeURIComponent(id)}/release`, {
      method: "POST",
    }),

  sendOperatorMessage: (
    id: string,
    text: string,
    action?: string,
    payload?: Record<string, unknown>
  ) =>
    requestJson(`/api/ops/conversations/${encodeURIComponent(id)}/operator-message`, {
      method: "POST",
      body: JSON.stringify({ text, action: action || null, payload: payload || {} }),
    }),

  triggerVoiceCall: (id: string) =>
    requestJson<VoiceCallResult>(
      `/api/ops/conversations/${encodeURIComponent(id)}/voice-call`,
      { method: "POST" }
    ),

  listPatterns: () => requestJson<PatternListResponse>("/api/ops/patterns"),

  createPattern: (body: {
    cue_tags: string[];
    language: string;
    intent: "reattempt" | "prepaid" | "rto";
    day_offset?: number;
    slot?: "morning" | "afternoon" | "evening";
    rto_reason?: string;
  }) => requestJson("/api/ops/patterns", { method: "POST", body: JSON.stringify(body) }),

  approveCandidate: (id: number) =>
    requestJson(`/api/ops/patterns/candidates/${id}/approve`, { method: "POST" }),

  rejectCandidate: (id: number) =>
    requestJson(`/api/ops/patterns/candidates/${id}/reject`, { method: "POST" }),

  deactivatePattern: (id: number) =>
    requestJson<{ id: number; is_active: boolean; status: string }>(
      `/api/ops/patterns/${id}/deactivate`,
      { method: "POST" }
    ),

  activatePattern: (id: number) =>
    requestJson<{ id: number; is_active: boolean; status: string }>(
      `/api/ops/patterns/${id}/activate`,
      { method: "POST" }
    ),

  listBrands: () => requestJson<BrandPolicy[]>("/api/ops/brands"),

  saveBrand: (brand: string, body: Omit<BrandPolicy, "brand">) =>
    requestJson<BrandPolicy>(`/api/ops/brands/${encodeURIComponent(brand)}`, {
      method: "PUT",
      body: JSON.stringify(body),
    }),

  getEvalSummary: () => requestJson<EvalSummaryResponse>("/api/ops/eval-summary"),

  createDemoSession: () =>
    requestPublicJson<DemoSessionSnapshot>("/api/demo/sessions", { method: "POST" }),

  getDemoSession: (sessionId: string) =>
    requestPublicJson<DemoSessionSnapshot>(`/api/demo/sessions/${encodeURIComponent(sessionId)}`),

  resetDemoSession: (sessionId: string) =>
    requestPublicJson<DemoSessionSnapshot>(
      `/api/demo/sessions/${encodeURIComponent(sessionId)}/reset`,
      { method: "POST" }
    ),

  sendDemoCustomerReply: (sessionId: string, conversationId: string, selection: CustomerSelection) =>
    requestPublicJson<{ snapshot: DemoSessionSnapshot; replies: string[]; decision_intent?: string }>(
      `/api/demo/sessions/${encodeURIComponent(sessionId)}/messages`,
      {
        method: "POST",
        body: JSON.stringify({ conversation_id: conversationId, selection }),
      }
    ),

  demoTakeover: (sessionId: string, conversationId: string) =>
    requestPublicJson<DemoSessionSnapshot>(
      `/api/demo/sessions/${encodeURIComponent(sessionId)}/conversations/${encodeURIComponent(conversationId)}/takeover`,
      { method: "POST" }
    ),

  demoRelease: (sessionId: string, conversationId: string) =>
    requestPublicJson<DemoSessionSnapshot>(
      `/api/demo/sessions/${encodeURIComponent(sessionId)}/conversations/${encodeURIComponent(conversationId)}/release`,
      { method: "POST" }
    ),

  demoOperatorMessage: (
    sessionId: string,
    conversationId: string,
    text: string,
    action?: string,
    actionPayload?: Record<string, unknown>
  ) =>
    requestPublicJson<DemoSessionSnapshot>(
      `/api/demo/sessions/${encodeURIComponent(sessionId)}/conversations/${encodeURIComponent(conversationId)}/operator-message`,
      {
        method: "POST",
        body: JSON.stringify({ text, action: action || null, action_payload: actionPayload || null }),
      }
    ),

  demoVoiceCall: (sessionId: string, conversationId: string) =>
    requestPublicJson<VoiceCallResult>(
      `/api/demo/sessions/${encodeURIComponent(sessionId)}/conversations/${encodeURIComponent(conversationId)}/voice-call`,
      { method: "POST" }
    ),
};
