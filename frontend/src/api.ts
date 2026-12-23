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

const OPS_AUTH_STORAGE_KEY = "resqflow_ops_basic_auth";

export class ApiError extends Error {
  status: number;
  constructor(status: number, message: string) {
    super(message);
    this.status = status;
  }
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

async function requestJson<T>(url: string, init?: RequestInit): Promise<T> {
  const headers = new Headers(init?.headers || {});
  if (!headers.has("Content-Type")) {
    headers.set("Content-Type", "application/json");
  }
  if (url.startsWith("/api/ops") || url.startsWith("/api/chat")) {
    const auth = getOpsAuthHeader();
    if (auth) {
      headers.set("Authorization", auth);
    }
  }
  const res = await fetch(url, {
    credentials: "omit",
    ...init,
    headers,
  });
  if (!res.ok) {
    let message = `HTTP ${res.status}`;
    try {
      const body = await res.json();
      if (body?.detail) message = String(body.detail);
    } catch {
      // ignore non-json errors
    }
    throw new ApiError(res.status, message);
  }
  return res.json() as Promise<T>;
}

export const api = {
  getOpsAuthStatus: () => requestJson<OpsAuthStatus>("/api/auth/ops-status"),

  getRuntimeStatus: () => requestJson<RuntimeStatusResponse>("/api/ops/runtime-status"),

  getMetrics: () => requestJson<OpsMetrics>("/api/ops/metrics"),

  listConversations: (params: Record<string, string>) => {
    const qs = new URLSearchParams();
    Object.entries(params).forEach(([k, v]) => {
      if (v) qs.set(k, v);
    });
    const suffix = qs.toString() ? `?${qs.toString()}` : "";
    return requestJson<ConversationSummary[]>(`/api/ops/conversations${suffix}`);
  },

  getConversation: (id: string) =>
    requestJson<ConversationDetail>(`/api/ops/conversations/${encodeURIComponent(id)}`),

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

  simulateCustomerReply: (id: string, text: string) =>
    requestJson<{ messages: Array<{ text: string }> }>(
      `/api/chat/${encodeURIComponent(id)}/customer-reply`,
      { method: "POST", body: JSON.stringify({ text }) }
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

  listPatterns: () =>
    requestJson<PatternListResponse>("/api/ops/patterns"),

  createPattern: (body: {
    cue_tags: string[];
    language: string;
    intent: "reattempt" | "prepaid" | "rto";
    day_offset?: number;
    slot?: "morning" | "afternoon" | "evening";
    rto_reason?: string;
  }) =>
    requestJson("/api/ops/patterns", { method: "POST", body: JSON.stringify(body) }),

  approveCandidate: (id: number) =>
    requestJson(`/api/ops/patterns/candidates/${id}/approve`, { method: "POST" }),

  rejectCandidate: (id: number) =>
    requestJson(`/api/ops/patterns/candidates/${id}/reject`, { method: "POST" }),

  listBrands: () => requestJson<BrandPolicy[]>("/api/ops/brands"),

  saveBrand: (brand: string, body: Omit<BrandPolicy, "brand">) =>
    requestJson<BrandPolicy>(`/api/ops/brands/${encodeURIComponent(brand)}`, {
      method: "PUT",
      body: JSON.stringify(body),
    }),

  getEvalSummary: () => requestJson<EvalSummaryResponse>("/api/ops/eval-summary"),
};
