import {
  MOCK_ACTION_ITEMS,
  MOCK_EMAILS,
  MOCK_MEETINGS,
  MOCK_STATS,
  MOCK_SUMMARY,
  MOCK_TRANSCRIPT,
  MOCK_USER,
  type ActionItemRead,
  type ChatSessionDetail,
  type ChatSessionRead,
  type EmailLogRead,
  type MeetingRead,
  type MeetingStatsResponse,
  type SearchResponse,
  type SummaryRead,
  type TranscriptPageResponse,
  type UserRead,
} from "./mock-data";

export const API_BASE_URL =
  process.env.NEXT_PUBLIC_API_URL || "http://localhost:8000";
export const USE_MOCK = process.env.NEXT_PUBLIC_USE_MOCK === "true";

export interface JobRunRead {
  id: string;
  job_name: string;
  idempotency_key: string;
  meeting_id: string | null;
  status: string;
  attempts: number;
  max_attempts: number;
  last_error: string | null;
  started_at: string | null;
  finished_at: string | null;
  created_at: string;
}

export interface JobsPageResponse {
  total: number;
  limit: number;
  offset: number;
  counts_by_status: Record<string, number>;
  items: JobRunRead[];
}

export interface CommitmentRead {
  id: string;
  meeting_id: string;
  meeting_title: string | null;
  meeting_date: string | null;
  speaker_participant_id: string | null;
  owner_name: string;
  text: string;
  quote: string;
  source_segment_id: string | null;
  promised_at_ms: number;
  due_date: string | null;
  status: "open" | "done" | "overdue" | "unclear";
  resolved_in_meeting_id: string | null;
  resolved_meeting_title: string | null;
  resolved_segment_id: string | null;
  action_item_id: string | null;
  confidence: number;
  created_at: string;
  updated_at: string;
}

export interface MeetingBriefCommitment {
  id: string;
  owner_name: string;
  text: string;
  quote: string;
  promised_at_ms: number;
  due_date: string | null;
  status: "open" | "done" | "overdue" | "unclear";
  source_meeting_id: string;
  source_meeting_title: string;
  source_meeting_date: string;
}

export interface MeetingBriefResponse {
  meeting_id: string;
  meeting_title: string;
  commitments: MeetingBriefCommitment[];
}

export interface LiveCatchupResponse {
  meeting_id: string;
  bullets: string[];
  decisions_so_far: string[];
  current_topic: string;
  open_questions: string[];
  mentions_of_user: string[];
  has_partial_segments: boolean;
  last_covered_ms: number;
  generated_at: string;
  cache_hit: boolean;
}

export interface LiveAskCitation {
  meeting_id: string;
  meeting_title: string;
  segment_ids: string[];
  speaker: string;
  start_ms: number;
  end_ms: number;
  quote: string;
}

export interface LiveAskResponse {
  meeting_id: string;
  answer: string;
  citations: LiveAskCitation[];
  has_partial_citations: boolean;
  latency_ms: number;
  generated_at: string;
}

export interface UserSettings {
  output_language: "en" | "hi" | "hinglish";
  pii_redaction_enabled: boolean;
  pii_keep_original: boolean;
}

export interface MeetingWithHealth extends MeetingRead {
  health?: {
    health_score: number;
    breakdown?: Record<string, number>;
    tips?: string[];
  } | null;
  pii_redaction_enabled?: boolean | null;
  pii_keep_original?: boolean | null;
}

const CSRF_STORAGE_KEY = "vinxa_csrf_token";
let cachedCsrfToken: string | null = null;

function storeCsrfToken(token: string | null): void {
  cachedCsrfToken = token;
  if (typeof window === "undefined") return;
  try {
    if (token) {
      window.sessionStorage.setItem(CSRF_STORAGE_KEY, token);
    } else {
      window.sessionStorage.removeItem(CSRF_STORAGE_KEY);
    }
  } catch {
    // ignore storage errors
  }
}

export function getCsrfTokenFromCookie(): string | null {
  if (typeof document === "undefined") return cachedCsrfToken;
  const match = document.cookie
    .split("; ")
    .find((row) => row.startsWith("vinxa_csrf="));
  if (match) {
    const val = decodeURIComponent(match.split("=")[1] || "");
    if (val) return val;
  }
  if (cachedCsrfToken) return cachedCsrfToken;
  try {
    const stored = window.sessionStorage.getItem(CSRF_STORAGE_KEY);
    if (stored) {
      cachedCsrfToken = stored;
      return stored;
    }
  } catch {
    // ignore storage errors
  }
  return null;
}

export async function ensureCsrfToken(
  forceRefresh = false
): Promise<string | null> {
  if (!forceRefresh) {
    const existing = getCsrfTokenFromCookie();
    if (existing) return existing;
  }
  if (typeof window === "undefined" || USE_MOCK) return null;
  try {
    const res = await fetch(`${API_BASE_URL}/api/auth/me`, {
      credentials: "include",
    });
    const headerToken = res.headers.get("X-CSRF-Token");
    if (headerToken) {
      storeCsrfToken(headerToken);
      return headerToken;
    }
  } catch {
    // ignore network failure
  }
  return getCsrfTokenFromCookie();
}

const CSRF_EXEMPT_PATHS = new Set([
  "/api/auth/login",
  "/api/auth/signup",
  "/api/auth/logout",
]);

async function apiFetch<T>(
  path: string,
  init?: RequestInit,
  retriedCsrf = false
): Promise<T> {
  const method = (init?.method || "GET").toUpperCase();
  const needsCsrf =
    method !== "GET" &&
    method !== "HEAD" &&
    method !== "OPTIONS" &&
    !CSRF_EXEMPT_PATHS.has(path);

  const csrfToken = needsCsrf ? await ensureCsrfToken() : null;

  const res = await fetch(`${API_BASE_URL}${path}`, {
    ...init,
    credentials: "include",
    headers: {
      "Content-Type": "application/json",
      ...(csrfToken ? { "X-CSRF-Token": csrfToken } : {}),
      ...(init?.headers || {}),
    },
  });

  const respCsrf = res.headers.get("X-CSRF-Token");
  if (respCsrf) {
    storeCsrfToken(respCsrf);
  }

  if (!res.ok) {
    let message = `Request failed (${res.status})`;
    let code: string | undefined;
    try {
      const errBody = await res.json();
      code = errBody?.error?.code;
      message = errBody?.error?.message || errBody?.detail || message;
    } catch {
      // ignore parse failure
    }
    if (
      res.status === 403 &&
      needsCsrf &&
      !retriedCsrf &&
      (code === "csrf_failed" || message.toLowerCase().includes("csrf"))
    ) {
      await ensureCsrfToken(true);
      return apiFetch<T>(path, init, true);
    }
    throw new Error(message);
  }
  return (await res.json()) as T;
}

export const api = {
  // Auth
  signup: async (payload: {
    email: string;
    password: string;
    name: string;
  }): Promise<UserRead> => {
    if (USE_MOCK)
      return { ...MOCK_USER, email: payload.email, name: payload.name };
    return apiFetch<UserRead>("/api/auth/signup", {
      method: "POST",
      body: JSON.stringify(payload),
    });
  },
  login: async (payload: {
    email: string;
    password: string;
  }): Promise<UserRead> => {
    if (USE_MOCK) return { ...MOCK_USER, email: payload.email };
    return apiFetch<UserRead>("/api/auth/login", {
      method: "POST",
      body: JSON.stringify(payload),
    });
  },
  logout: async (): Promise<void> => {
    if (USE_MOCK) return;
    await apiFetch("/api/auth/logout", { method: "POST" });
    storeCsrfToken(null);
  },
  me: async (): Promise<UserRead | null> => {
    if (USE_MOCK) return MOCK_USER;
    try {
      return await apiFetch<UserRead>("/api/auth/me");
    } catch {
      return null;
    }
  },

  // Meetings
  listMeetings: async (): Promise<MeetingWithHealth[]> => {
    if (USE_MOCK) return MOCK_MEETINGS;
    return apiFetch<MeetingWithHealth[]>("/api/meetings");
  },
  createMeeting: async (payload: {
    meeting_url: string;
    title?: string;
    join_at?: string | null;
    language?: "auto" | "en" | "hi" | "hinglish";
    pii_redaction_enabled?: boolean | null;
  }): Promise<MeetingWithHealth> => {
    if (USE_MOCK) {
      return {
        ...MOCK_MEETINGS[0],
        id: crypto.randomUUID(),
        title: payload.title || "Mock Meeting",
        meeting_url: payload.meeting_url,
        status: "joining",
      };
    }
    return apiFetch<MeetingWithHealth>("/api/meetings", {
      method: "POST",
      body: JSON.stringify(payload),
    });
  },
  getMeeting: async (id: string): Promise<MeetingWithHealth> => {
    if (USE_MOCK)
      return MOCK_MEETINGS.find((m) => m.id === id) || MOCK_MEETINGS[0];
    return apiFetch<MeetingWithHealth>(`/api/meetings/${id}`);
  },
  replayDemoMeeting: async (): Promise<MeetingWithHealth> => {
    if (USE_MOCK) {
      return {
        ...MOCK_MEETINGS[0],
        id: crypto.randomUUID(),
        title: "Heavy-Overlap Demo Replay",
        status: "joining",
      };
    }
    return apiFetch<MeetingWithHealth>("/api/meetings/replay-demo", {
      method: "POST",
    });
  },
  getUserSettings: async (): Promise<UserSettings> => {
    if (USE_MOCK) {
      return {
        output_language: "en",
        pii_redaction_enabled: false,
        pii_keep_original: false,
      };
    }
    return apiFetch<UserSettings>("/api/auth/settings");
  },
  updateUserSettings: async (
    payload: Partial<UserSettings>
  ): Promise<UserSettings> => {
    return apiFetch<UserSettings>("/api/auth/settings", {
      method: "PATCH",
      body: JSON.stringify(payload),
    });
  },
  updateMeetingSettings: async (
    meetingId: string,
    payload: {
      language?: string;
      pii_redaction_enabled?: boolean | null;
      pii_keep_original?: boolean | null;
    }
  ): Promise<MeetingWithHealth> => {
    return apiFetch<MeetingWithHealth>(`/api/meetings/${meetingId}/settings`, {
      method: "PATCH",
      body: JSON.stringify(payload),
    });
  },
  leaveMeeting: async (id: string): Promise<void> => {
    if (USE_MOCK) return;
    await apiFetch(`/api/meetings/${id}/leave`, { method: "POST" });
  },
  getTranscript: async (
    id: string,
    mode: "turns" | "segments" = "segments",
    includeOverlap = true
  ): Promise<TranscriptPageResponse> => {
    if (USE_MOCK) return MOCK_TRANSCRIPT;
    return apiFetch<TranscriptPageResponse>(
      `/api/meetings/${id}/transcript?mode=${mode}&include_overlap=${includeOverlap}`
    );
  },
  getStats: async (id: string): Promise<MeetingStatsResponse> => {
    if (USE_MOCK) return MOCK_STATS;
    return apiFetch<MeetingStatsResponse>(`/api/meetings/${id}/stats`);
  },
  getSummary: async (id: string): Promise<SummaryRead | null> => {
    if (USE_MOCK) return MOCK_SUMMARY;
    try {
      return await apiFetch<SummaryRead>(`/api/meetings/${id}/summary`);
    } catch {
      return null;
    }
  },
  regenerateSummary: async (id: string): Promise<SummaryRead> => {
    if (USE_MOCK) return MOCK_SUMMARY;
    return apiFetch<SummaryRead>(`/api/meetings/${id}/regenerate-summary`, {
      method: "POST",
    });
  },

  // Action Items
  listActionItems: async (params?: {
    owner?: string;
    status?: string;
    meeting_id?: string;
  }): Promise<ActionItemRead[]> => {
    if (USE_MOCK) return MOCK_ACTION_ITEMS;
    const sp = new URLSearchParams();
    if (params?.owner) sp.set("owner", params.owner);
    if (params?.status) sp.set("status", params.status);
    if (params?.meeting_id) sp.set("meeting_id", params.meeting_id);
    const qs = sp.toString() ? `?${sp.toString()}` : "";
    return apiFetch<ActionItemRead[]>(`/api/action-items${qs}`);
  },
  updateActionItem: async (
    id: string,
    payload: Partial<
      Pick<ActionItemRead, "status" | "priority" | "due_date" | "owner_name">
    >
  ): Promise<ActionItemRead> => {
    if (USE_MOCK) return { ...MOCK_ACTION_ITEMS[0], ...payload, id };
    return apiFetch<ActionItemRead>(`/api/action-items/${id}`, {
      method: "PATCH",
      body: JSON.stringify(payload),
    });
  },

  // Emails
  listMeetingEmails: async (meetingId: string): Promise<EmailLogRead[]> => {
    if (USE_MOCK) return MOCK_EMAILS;
    return apiFetch<EmailLogRead[]>(`/api/meetings/${meetingId}/emails`);
  },
  generateMeetingEmails: async (meetingId: string): Promise<EmailLogRead[]> => {
    if (USE_MOCK) return MOCK_EMAILS;
    return apiFetch<EmailLogRead[]>(
      `/api/meetings/${meetingId}/emails/generate`,
      {
        method: "POST",
      }
    );
  },
  updateEmailDraft: async (
    emailId: string,
    payload: { to_email?: string; subject?: string; body_html?: string }
  ): Promise<EmailLogRead> => {
    if (USE_MOCK) return { ...MOCK_EMAILS[0], ...payload, id: emailId };
    return apiFetch<EmailLogRead>(`/api/emails/${emailId}`, {
      method: "PATCH",
      body: JSON.stringify(payload),
    });
  },
  sendMeetingEmails: async (
    meetingId: string,
    emailIds?: string[]
  ): Promise<{
    sent_count: number;
    failed_count: number;
    emails: EmailLogRead[];
  }> => {
    if (USE_MOCK) {
      return {
        sent_count: MOCK_EMAILS.length,
        failed_count: 0,
        emails: MOCK_EMAILS.map((e) => ({ ...e, status: "sent" })),
      };
    }
    return apiFetch(`/api/meetings/${meetingId}/emails/send`, {
      method: "POST",
      body: JSON.stringify({ email_ids: emailIds || [] }),
    });
  },

  // Chat & Search
  listChatSessions: async (): Promise<ChatSessionRead[]> => {
    if (USE_MOCK) return [];
    return apiFetch<ChatSessionRead[]>("/api/chat/sessions");
  },
  createChatSession: async (payload: {
    title: string;
    scope: "all" | "meeting" | "selected";
    meeting_ids: string[];
  }): Promise<ChatSessionRead> => {
    if (USE_MOCK) {
      return {
        id: crypto.randomUUID(),
        user_id: MOCK_USER.id,
        title: payload.title,
        scope: payload.scope,
        meeting_ids: payload.meeting_ids,
        created_at: new Date().toISOString(),
        updated_at: new Date().toISOString(),
      };
    }
    return apiFetch<ChatSessionRead>("/api/chat/sessions", {
      method: "POST",
      body: JSON.stringify(payload),
    });
  },
  getChatSession: async (id: string): Promise<ChatSessionDetail> => {
    if (USE_MOCK) {
      return {
        id,
        user_id: MOCK_USER.id,
        title: "Mock Chat",
        scope: "all",
        meeting_ids: [],
        created_at: new Date().toISOString(),
        updated_at: new Date().toISOString(),
        messages: [],
      };
    }
    return apiFetch<ChatSessionDetail>(`/api/chat/sessions/${id}`);
  },
  searchTranscripts: async (q: string): Promise<SearchResponse> => {
    if (USE_MOCK) return { query: q, total: 0, hits: [] };
    return apiFetch<SearchResponse>(`/api/search?q=${encodeURIComponent(q)}`, {
      method: "POST",
    });
  },
  listAdminJobs: async (status?: string): Promise<JobsPageResponse> => {
    if (USE_MOCK) {
      return {
        total: 0,
        limit: 50,
        offset: 0,
        counts_by_status: {},
        items: [],
      };
    }
    const qs = status ? `?status=${encodeURIComponent(status)}` : "";
    return apiFetch<JobsPageResponse>(`/api/admin/jobs${qs}`);
  },
  retryAdminJob: async (jobId: string): Promise<JobRunRead> => {
    return apiFetch<JobRunRead>(`/api/admin/jobs/${jobId}/retry`, {
      method: "POST",
    });
  },
  listCommitments: async (params?: {
    status?: string;
    owner?: string;
    meeting_id?: string;
  }): Promise<CommitmentRead[]> => {
    if (USE_MOCK) return [];
    const qs = new URLSearchParams();
    if (params?.status) qs.set("status", params.status);
    if (params?.owner) qs.set("owner", params.owner);
    if (params?.meeting_id) qs.set("meeting_id", params.meeting_id);
    const suffix = qs.toString() ? `?${qs.toString()}` : "";
    return apiFetch<CommitmentRead[]>(`/api/commitments${suffix}`);
  },
  markCommitmentStatus: async (
    commitmentId: string,
    status: "open" | "done" | "overdue" | "unclear"
  ): Promise<CommitmentRead> => {
    return apiFetch<CommitmentRead>(`/api/commitments/${commitmentId}`, {
      method: "PATCH",
      body: JSON.stringify({ status }),
    });
  },
  getMeetingBrief: async (meetingId: string): Promise<MeetingBriefResponse> => {
    if (USE_MOCK) {
      return {
        meeting_id: meetingId,
        meeting_title: "Mock Meeting",
        commitments: [],
      };
    }
    return apiFetch<MeetingBriefResponse>(`/api/meetings/${meetingId}/brief`);
  },
  catchupMeeting: async (
    meetingId: string,
    minutes?: number
  ): Promise<LiveCatchupResponse> => {
    const qs = minutes ? `?minutes=${minutes}` : "";
    return apiFetch<LiveCatchupResponse>(
      `/api/meetings/${meetingId}/catchup${qs}`,
      { method: "POST" }
    );
  },
  liveAskMeeting: async (
    meetingId: string,
    question: string
  ): Promise<LiveAskResponse> => {
    return apiFetch<LiveAskResponse>(`/api/meetings/${meetingId}/live-ask`, {
      method: "POST",
      body: JSON.stringify({ question }),
    });
  },
  createBrowserSession: async (payload?: {
    title?: string;
    language?: string;
    pii_redaction_enabled?: boolean | null;
    speaker_name?: string;
  }): Promise<MeetingWithHealth> => {
    if (USE_MOCK) {
      return {
        ...MOCK_MEETINGS[0],
        id: crypto.randomUUID(),
        title: payload?.title || "Browser Recording",
        platform: "other",
        status: "in_call",
      };
    }
    return apiFetch<MeetingWithHealth>("/api/meetings/browser-session", {
      method: "POST",
      body: JSON.stringify(payload || {}),
    });
  },
  stopBrowserSession: async (meetingId: string): Promise<MeetingWithHealth> => {
    if (USE_MOCK) return MOCK_MEETINGS[0];
    return apiFetch<MeetingWithHealth>(
      `/api/meetings/${meetingId}/browser-session/stop`,
      { method: "POST" }
    );
  },
  createMeetingShare: async (
    meetingId: string,
    password?: string
  ): Promise<{
    id: string;
    share_token: string;
    password_protected: boolean;
  }> => {
    if (USE_MOCK) {
      return {
        id: "mock-share",
        share_token: "mock-share-token",
        password_protected: Boolean(password),
      };
    }
    return apiFetch(`/api/meetings/${meetingId}/share`, {
      method: "POST",
      body: JSON.stringify(password ? { password } : {}),
    });
  },
  accessSharedMeeting: async (
    shareToken: string,
    password?: string
  ): Promise<{
    meeting: {
      id: string;
      title: string;
      platform: string;
      created_at?: string;
      health?: { score: number } | null;
    };
    summary: {
      tldr: string;
      decisions?: Array<{ text: string; decided_by?: string }>;
      unanswered_questions?: Array<{
        speaker?: string;
        quote: string;
        start_ms?: number;
      }>;
    } | null;
    action_items?: Array<{
      id: string;
      owner_name: string;
      description: string;
      due_date?: string | null;
      priority: string;
      status: string;
    }>;
    segments: Array<{
      speaker_name: string;
      start_ms: number;
      end_ms: number;
      text: string;
    }>;
  }> => {
    return apiFetch(`/api/share/${shareToken}`, {
      method: "POST",
      body: JSON.stringify(password ? { password } : {}),
    });
  },
  listSoundbites: async (
    meetingId: string
  ): Promise<
    Array<{
      id: string;
      meeting_id: string;
      share_token: string;
      title: string;
      start_ms: number;
      end_ms: number;
      speaker_names: string[];
      text: string;
    }>
  > => {
    if (USE_MOCK) return [];
    return apiFetch(`/api/meetings/${meetingId}/soundbites`);
  },
  createSoundbite: async (
    meetingId: string,
    payload: { start_ms: number; end_ms: number; title?: string }
  ): Promise<{
    id: string;
    share_token: string;
    title: string;
    start_ms: number;
    end_ms: number;
    text: string;
  }> => {
    return apiFetch(`/api/meetings/${meetingId}/soundbites`, {
      method: "POST",
      body: JSON.stringify(payload),
    });
  },
  exportActionItemsWebhook: async (payload: {
    webhook_url: string;
    target: "jira" | "azure_devops" | "custom";
    meeting_id?: string;
    action_item_ids?: string[];
  }): Promise<{
    sent_count: number;
    failed_count: number;
    target: string;
    status: string;
  }> => {
    return apiFetch("/api/action-items/webhook", {
      method: "POST",
      body: JSON.stringify(payload),
    });
  },
};
