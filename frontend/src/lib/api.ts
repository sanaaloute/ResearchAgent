/**
 * Fully typed API client for the Deep Research SaaS backend.
 * Contract: docs/api-contract.md — base URL `/api/v1`.
 *
 * - Bearer tokens are stored in localStorage.
 * - On a 401 the client performs a single-flight token refresh (concurrent
 *   requests share one refresh call) and retries the original request once.
 * - SSE helpers stream research events and chat tokens via fetch + ReadableStream.
 */

// ---------------------------------------------------------------------------
// Models (docs/api-contract.md)
// ---------------------------------------------------------------------------

export interface AuthTokens {
  access_token: string;
  refresh_token: string;
  token_type: string;
  expires_in: number;
}

export interface User {
  id: string;
  email: string;
  full_name: string;
  is_active: boolean;
  is_superadmin: boolean;
  created_at: string;
}

export interface AuthResponse {
  user: User;
  tokens: AuthTokens;
}

export type OrgRole = "owner" | "admin" | "member" | "viewer";
export type WorkspaceRole = "owner" | "editor" | "viewer";

export interface Organization {
  id: string;
  name: string;
  slug: string;
  created_at: string;
  /** Caller's role within the org, when returned by list endpoints. */
  role?: OrgRole;
}

export interface OrgMember {
  user_id: string;
  email: string;
  full_name: string;
  role: OrgRole;
}

export interface Team {
  id: string;
  org_id: string;
  name: string;
  member_count?: number;
}

export interface Invitation {
  token: string;
  email: string;
  role: OrgRole;
}

export interface Workspace {
  id: string;
  org_id: string;
  name: string;
  description?: string | null;
  created_at: string;
  role?: WorkspaceRole;
}

export interface WorkspaceMember {
  user_id: string;
  email: string;
  full_name: string;
  role: WorkspaceRole;
}

/** A folder in the workspace document tree. `parent_id: null` = top level. */
export interface Folder {
  id: string;
  workspace_id: string;
  parent_id: string | null;
  name: string;
  created_at: string;
}

export type DocumentStatus = "uploaded" | "parsing" | "ready" | "failed";

/** Named to avoid colliding with the DOM `Document` type. */
export interface ResearchDocument {
  id: string;
  workspace_id: string;
  filename: string;
  content_type: string;
  size_bytes: number;
  status: DocumentStatus;
  error?: string | null;
  page_count?: number | null;
  chunk_count: number;
  created_at: string;
}

export interface DocumentChunk {
  index: number;
  text: string;
  heading_path?: string[];
}

export interface DocumentPreview {
  document_id: string;
  markdown: string;
  chunks: DocumentChunk[];
}

export interface Citation {
  source_id: string;
  file?: string;
  excerpt: string;
  location?: string;
}

export interface ResearchClaim {
  statement: string;
  type?: "fact" | "inference" | "conflict" | "insufficient_evidence" | string;
  citations: Citation[];
}

export type ResearchStatus =
  | "pending"
  | "running"
  | "awaiting_review"
  | "completed"
  | "partial"
  | "failed";

export interface ResearchRun {
  id: string;
  workspace_id: string;
  question: string;
  status: ResearchStatus;
  report_markdown?: string | null;
  claims?: ResearchClaim[] | null;
  limitations?: string[] | null;
  /** Documents the run was scoped to; null/absent = whole workspace. */
  document_selection?: DocumentSelection | null;
  created_at: string;
  updated_at?: string;
}

/** Echo of the document scope a research run was created with. */
export interface DocumentSelection {
  document_ids: string[];
  filenames: string[];
}

/** SSE event emitted by GET /research/{id}/events. */
export interface ResearchEvent {
  type: string;
  message?: string;
  node?: string;
  data?: unknown;
  [key: string]: unknown;
}

export interface ExecutionTrace {
  run_id: string;
  status: ResearchStatus;
  events: ResearchEvent[];
  [key: string]: unknown;
}

export interface Conversation {
  id: string;
  workspace_id: string;
  title?: string | null;
  created_at: string;
}

export interface ChatMessage {
  id: string;
  conversation_id: string;
  role: "user" | "assistant";
  content: string;
  citations?: Citation[] | null;
  created_at: string;
}

export interface ConversationDetail extends Conversation {
  messages: ChatMessage[];
}

/** SSE event emitted while streaming a chat answer. */
export interface ChatStreamEvent {
  type: "token" | "citations" | "done";
  content?: string;
  citations?: Citation[];
}

export interface CapabilityResult {
  document_id?: string;
  result?: string;
  data?: unknown;
  [key: string]: unknown;
}

export interface ConvertResult {
  download_url: string;
  [key: string]: unknown;
}

export interface ReportSummary {
  id: string;
  workspace_id: string;
  title?: string;
  question?: string;
  created_at: string;
}

export interface Report extends ReportSummary {
  report_markdown?: string | null;
  claims?: ResearchClaim[] | null;
  limitations?: string[] | null;
}

export interface LLMSettings {
  provider: string | null;
  model: string | null;
}

export interface ProviderModelInfo {
  id: string;
  label: string;
  tier: "basic" | "standard" | "professional";
}

export interface ProviderInfo {
  id: string;
  label: string;
  models: ProviderModelInfo[];
}

export interface ApiKey {
  id: string;
  name: string;
  scopes: string[];
  prefix?: string;
  created_at: string;
  last_used_at?: string | null;
}

export interface CreatedApiKey {
  id: string;
  /** Full key — returned exactly once at creation time. */
  key: string;
}

export interface PlanQuotas {
  documents: number;
  storage_mb: number;
  research_runs_monthly: number;
  tokens_monthly: number;
  seats: number;
}

export interface Plan {
  id: string;
  name: string;
  price_monthly: number;
  quotas: PlanQuotas;
}

export interface Subscription {
  plan_id: string;
  plan_name?: string;
  status: string;
  current_period_end?: string;
}

export interface UsageMetric {
  used: number;
  quota: number;
}

export interface Usage {
  period_start?: string;
  period_end?: string;
  documents: UsageMetric;
  storage_mb: UsageMetric;
  research_runs_monthly: UsageMetric;
  tokens_monthly: UsageMetric;
  seats: UsageMetric;
}

export interface AuditLogEntry {
  id: string;
  org_id?: string;
  actor_email?: string;
  action: string;
  created_at: string;
  [key: string]: unknown;
}

export interface Paginated<T> {
  items: T[];
  total: number;
}

export interface ListParams {
  limit?: number;
  offset?: number;
}

/**
 * Filters for GET /workspaces/{wid}/documents.
 * - `folder_id`: a folder id, or the literal string "root" for un-filed docs;
 *   omitted = all documents.
 * - `q`: filename substring search.
 * - `sort`: e.g. "created_at_desc" (default), "name_asc", "size_desc".
 */
export interface DocumentListParams extends ListParams {
  folder_id?: string;
  q?: string;
  sort?: string;
}

export type OAuthProvider = "google" | "github";

// ---------------------------------------------------------------------------
// Token storage
// ---------------------------------------------------------------------------

const ACCESS_TOKEN_KEY = "deepresearch.access_token";
const REFRESH_TOKEN_KEY = "deepresearch.refresh_token";

function storage(): Storage | null {
  return typeof window === "undefined" ? null : window.localStorage;
}

export const tokenStore = {
  getAccessToken(): string | null {
    return storage()?.getItem(ACCESS_TOKEN_KEY) ?? null;
  },
  getRefreshToken(): string | null {
    return storage()?.getItem(REFRESH_TOKEN_KEY) ?? null;
  },
  setTokens(tokens: AuthTokens): void {
    storage()?.setItem(ACCESS_TOKEN_KEY, tokens.access_token);
    storage()?.setItem(REFRESH_TOKEN_KEY, tokens.refresh_token);
  },
  clear(): void {
    storage()?.removeItem(ACCESS_TOKEN_KEY);
    storage()?.removeItem(REFRESH_TOKEN_KEY);
  },
};

// ---------------------------------------------------------------------------
// Core request machinery
// ---------------------------------------------------------------------------

export class ApiError extends Error {
  readonly status: number;
  readonly detail: string;

  constructor(status: number, detail: string) {
    super(detail);
    this.name = "ApiError";
    this.status = status;
    this.detail = detail;
  }
}

/** Base URL for all API calls. Empty string = same origin (dev rewrites proxy to the backend). */
export const API_BASE = `${process.env.NEXT_PUBLIC_API_URL ?? ""}/api/v1`;

/** Absolute URL to the backend root (no `/api/v1` prefix) — used by /health. */
export const BACKEND_BASE = process.env.NEXT_PUBLIC_API_URL ?? "";

type QueryValue = string | number | boolean | undefined | null;

function buildUrl(path: string, query?: Record<string, QueryValue>): string {
  const url = `${API_BASE}${path}`;
  if (!query) return url;
  const params = new URLSearchParams();
  for (const [key, value] of Object.entries(query)) {
    if (value !== undefined && value !== null) params.set(key, String(value));
  }
  const qs = params.toString();
  return qs ? `${url}?${qs}` : url;
}

/**
 * Called when the session can no longer be authenticated (refresh failed).
 * Defaults to redirecting to /login in the browser; tests may override.
 */
let onAuthFailure: () => void = () => {
  if (typeof window !== "undefined") {
    try {
      window.location.assign("/login");
    } catch {
      // Non-browser environments (e.g. jsdom) cannot navigate; ignore.
    }
  }
};

export function setOnAuthFailure(handler: () => void): void {
  onAuthFailure = handler;
}

/** Single-flight refresh: concurrent 401s share this one in-flight promise. */
let refreshPromise: Promise<AuthTokens> | null = null;

export async function refreshTokens(): Promise<AuthTokens> {
  if (refreshPromise) return refreshPromise;

  const refreshToken = tokenStore.getRefreshToken();
  if (!refreshToken) {
    tokenStore.clear();
    onAuthFailure();
    throw new ApiError(401, "No refresh token available");
  }

  refreshPromise = (async () => {
    try {
      const res = await fetch(buildUrl("/auth/refresh"), {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ refresh_token: refreshToken }),
      });
      if (!res.ok) {
        throw new ApiError(res.status, await readDetail(res));
      }
      const body = (await res.json()) as { tokens: AuthTokens };
      tokenStore.setTokens(body.tokens);
      return body.tokens;
    } catch (err) {
      tokenStore.clear();
      onAuthFailure();
      throw err;
    } finally {
      refreshPromise = null;
    }
  })();

  return refreshPromise;
}

async function readDetail(res: Response): Promise<string> {
  try {
    const body = (await res.json()) as { detail?: unknown };
    if (typeof body.detail === "string") return body.detail;
    return JSON.stringify(body.detail ?? body);
  } catch {
    return res.statusText || `HTTP ${res.status}`;
  }
}

export interface RequestOptions {
  method?: "GET" | "POST" | "PUT" | "PATCH" | "DELETE";
  body?: unknown;
  formData?: FormData;
  query?: Record<string, QueryValue>;
  /** Attach the Authorization header (default true). */
  auth?: boolean;
  /** Internal: set when retrying after a token refresh. */
  _retried?: boolean;
}

export async function request<T>(path: string, options: RequestOptions = {}): Promise<T> {
  const { method = "GET", body, formData, query, auth = true, _retried = false } = options;

  const headers: Record<string, string> = {};
  if (auth) {
    const token = tokenStore.getAccessToken();
    if (token) headers.Authorization = `Bearer ${token}`;
  }

  let payload: BodyInit | undefined;
  if (formData) {
    payload = formData; // browser sets multipart boundary
  } else if (body !== undefined) {
    headers["Content-Type"] = "application/json";
    payload = JSON.stringify(body);
  }

  const res = await fetch(buildUrl(path, query), { method, headers, body: payload });

  if (res.status === 401 && auth && !_retried) {
    await refreshTokens();
    return request<T>(path, { ...options, _retried: true });
  }

  if (res.status === 204) return undefined as T;
  if (!res.ok) throw new ApiError(res.status, await readDetail(res));
  return (await res.json()) as T;
}

// ---------------------------------------------------------------------------
// SSE streaming (research events + chat answers)
// ---------------------------------------------------------------------------

export interface StreamOptions<TEvent> {
  method?: "GET" | "POST";
  body?: unknown;
  onEvent: (event: TEvent) => void;
  signal?: AbortSignal;
}

/**
 * Consume a Server-Sent Events endpoint with fetch + ReadableStream.
 * Parses `data:` lines (blank-line delimited events) and JSON-decodes payloads.
 * Automatically refreshes the access token once on a 401 before streaming.
 */
export async function streamSSE<TEvent = Record<string, unknown>>(
  path: string,
  { method = "GET", body, onEvent, signal }: StreamOptions<TEvent>,
): Promise<void> {
  const doFetch = () => {
    const headers: Record<string, string> = {};
    const token = tokenStore.getAccessToken();
    if (token) headers.Authorization = `Bearer ${token}`;
    if (body !== undefined) headers["Content-Type"] = "application/json";
    return fetch(buildUrl(path), {
      method,
      headers,
      body: body !== undefined ? JSON.stringify(body) : undefined,
      signal,
    });
  };

  let res = await doFetch();
  if (res.status === 401) {
    await refreshTokens();
    res = await doFetch();
  }
  if (!res.ok) throw new ApiError(res.status, await readDetail(res));
  if (!res.body) throw new ApiError(res.status, "Response has no body to stream");

  const reader = res.body.getReader();
  const decoder = new TextDecoder();
  let buffer = "";

  const flushEvent = (raw: string) => {
    const data = raw
      .split("\n")
      .filter((line) => line.startsWith("data:"))
      .map((line) => line.slice(5).trimStart())
      .join("\n")
      .trim();
    if (!data || data === "[DONE]") return;
    try {
      onEvent(JSON.parse(data) as TEvent);
    } catch {
      onEvent({ type: "token", content: data } as TEvent);
    }
  };

  for (;;) {
    const { done, value } = await reader.read();
    if (done) break;
    buffer += decoder.decode(value, { stream: true });
    let idx: number;
    while ((idx = buffer.indexOf("\n\n")) !== -1) {
      flushEvent(buffer.slice(0, idx));
      buffer = buffer.slice(idx + 2);
    }
  }
  if (buffer.trim()) flushEvent(buffer);
}

// ---------------------------------------------------------------------------
// Endpoint groups
// ---------------------------------------------------------------------------

export const authApi = {
  register(input: {
    email: string;
    password: string;
    full_name: string;
    organization_name?: string;
  }) {
    return request<AuthResponse>("/auth/register", { method: "POST", body: input, auth: false });
  },
  login(input: { email: string; password: string }) {
    return request<AuthResponse>("/auth/login", { method: "POST", body: input, auth: false });
  },
  refresh(refreshToken: string) {
    return request<{ tokens: AuthTokens }>("/auth/refresh", {
      method: "POST",
      body: { refresh_token: refreshToken },
      auth: false,
    });
  },
  logout(refreshToken: string) {
    return request<void>("/auth/logout", {
      method: "POST",
      body: { refresh_token: refreshToken },
      auth: false,
    });
  },
  me() {
    return request<User>("/auth/me");
  },
  acceptInvite(input: { token: string; password: string; full_name: string }) {
    return request<AuthResponse>("/auth/accept-invite", { method: "POST", body: input, auth: false });
  },
  /** Browser entry point for the OAuth redirect flow. */
  oauthUrl(provider: OAuthProvider) {
    return buildUrl(`/auth/oauth/${provider}`);
  },
  /** Browser entry point for enterprise SAML SSO (302 to the org's IdP). */
  samlLoginUrl(orgSlug: string) {
    return buildUrl(`/auth/saml/${encodeURIComponent(orgSlug)}/login`);
  },
  oauthCallback(provider: OAuthProvider, code: string) {
    return request<AuthResponse>(`/auth/oauth/${provider}/callback`, {
      query: { code },
      auth: false,
    });
  },
};

export const orgsApi = {
  list(params?: ListParams) {
    return request<Paginated<Organization>>("/orgs", { query: { ...params } });
  },
  create(input: { name: string; slug?: string }) {
    return request<Organization>("/orgs", { method: "POST", body: input });
  },
  get(id: string) {
    return request<Organization>(`/orgs/${id}`);
  },
  update(id: string, input: { name?: string; slug?: string }) {
    return request<Organization>(`/orgs/${id}`, { method: "PATCH", body: input });
  },
  listMembers(id: string, params?: ListParams) {
    return request<Paginated<OrgMember>>(`/orgs/${id}/members`, { query: { ...params } });
  },
  addMember(id: string, input: { user_email: string; role: OrgRole }) {
    return request<OrgMember>(`/orgs/${id}/members`, { method: "POST", body: input });
  },
  updateMember(id: string, userId: string, input: { role: OrgRole }) {
    return request<OrgMember>(`/orgs/${id}/members/${userId}`, { method: "PATCH", body: input });
  },
  removeMember(id: string, userId: string) {
    return request<void>(`/orgs/${id}/members/${userId}`, { method: "DELETE" });
  },
  listTeams(id: string, params?: ListParams) {
    return request<Paginated<Team>>(`/orgs/${id}/teams`, { query: { ...params } });
  },
  createTeam(id: string, input: { name: string }) {
    return request<Team>(`/orgs/${id}/teams`, { method: "POST", body: input });
  },
  addTeamMember(id: string, teamId: string, input: { user_id: string }) {
    return request<void>(`/orgs/${id}/teams/${teamId}/members`, { method: "POST", body: input });
  },
  removeTeamMember(id: string, teamId: string, userId: string) {
    return request<void>(`/orgs/${id}/teams/${teamId}/members/${userId}`, { method: "DELETE" });
  },
  invite(id: string, input: { email: string; role: OrgRole }) {
    return request<Invitation>(`/orgs/${id}/invitations`, { method: "POST", body: input });
  },
};

export const workspacesApi = {
  list(orgId?: string, params?: ListParams) {
    return request<Paginated<Workspace>>("/workspaces", {
      query: { org_id: orgId, ...params },
    });
  },
  create(input: { org_id: string; name: string; description?: string }) {
    return request<Workspace>("/workspaces", { method: "POST", body: input });
  },
  get(id: string) {
    return request<Workspace>(`/workspaces/${id}`);
  },
  update(id: string, input: { name?: string; description?: string }) {
    return request<Workspace>(`/workspaces/${id}`, { method: "PATCH", body: input });
  },
  remove(id: string) {
    return request<void>(`/workspaces/${id}`, { method: "DELETE" });
  },
  listMembers(id: string, params?: ListParams) {
    return request<Paginated<WorkspaceMember>>(`/workspaces/${id}/members`, { query: { ...params } });
  },
  addMember(id: string, input: { user_id: string; role?: WorkspaceRole }) {
    return request<WorkspaceMember>(`/workspaces/${id}/members`, { method: "POST", body: input });
  },
  /**
   * Mirrors the org-member PATCH in docs/api-contract.md §Organizations.
   * The workspace section omits it, but role changes require it — the backend
   * implements the symmetric route.
   */
  updateMember(id: string, userId: string, input: { role: WorkspaceRole }) {
    return request<WorkspaceMember>(`/workspaces/${id}/members/${userId}`, {
      method: "PATCH",
      body: input,
    });
  },
  removeMember(id: string, userId: string) {
    return request<void>(`/workspaces/${id}/members/${userId}`, { method: "DELETE" });
  },
};

export const foldersApi = {
  /** Flat list — the client builds the tree. */
  list(workspaceId: string) {
    return request<Folder[]>(`/workspaces/${workspaceId}/folders`);
  },
  create(workspaceId: string, input: { name: string; parent_id?: string | null }) {
    return request<Folder>(`/workspaces/${workspaceId}/folders`, { method: "POST", body: input });
  },
  update(id: string, input: { name?: string; parent_id?: string | null }) {
    return request<Folder>(`/folders/${id}`, { method: "PATCH", body: input });
  },
  /** 204 on success; 409 (ApiError) when the folder is not empty. */
  remove(id: string) {
    return request<void>(`/folders/${id}`, { method: "DELETE" });
  },
};

export const documentsApi = {
  upload(workspaceId: string, file: File) {
    const formData = new FormData();
    formData.append("file", file);
    return request<ResearchDocument>(`/workspaces/${workspaceId}/documents`, {
      method: "POST",
      formData,
    });
  },
  list(workspaceId: string, params?: DocumentListParams) {
    return request<Paginated<ResearchDocument>>(`/workspaces/${workspaceId}/documents`, {
      query: { ...params },
    });
  },
  /** Move documents into a folder (`folder_id: null` = back to the root). */
  move(workspaceId: string, input: { document_ids: string[]; folder_id: string | null }) {
    return request<{ moved: number }>(`/workspaces/${workspaceId}/documents/move`, {
      method: "POST",
      body: input,
    });
  },
  get(id: string) {
    return request<ResearchDocument>(`/documents/${id}`);
  },
  preview(id: string) {
    return request<DocumentPreview>(`/documents/${id}/preview`);
  },
  reindex(id: string) {
    return request<ResearchDocument>(`/documents/${id}/reindex`, { method: "POST" });
  },
  remove(id: string) {
    return request<void>(`/documents/${id}`, { method: "DELETE" });
  },
};

export const researchApi = {
  create(
    workspaceId: string,
    input: {
      question: string;
      use_internet?: boolean;
      /** Scope the run to specific documents/folders; null/omitted = whole workspace. */
      document_ids?: string[] | null;
      folder_ids?: string[] | null;
    },
  ) {
    return request<ResearchRun>(`/workspaces/${workspaceId}/research`, {
      method: "POST",
      body: input,
    });
  },
  /**
   * Run history for a workspace. Not listed in docs/api-contract.md §Research,
   * but every other collection under /workspaces/{wid} is listable — the
   * backend exposes the symmetric route.
   */
  list(workspaceId: string, params?: ListParams) {
    return request<Paginated<ResearchRun>>(`/workspaces/${workspaceId}/research`, {
      query: { ...params },
    });
  },
  get(runId: string) {
    return request<ResearchRun>(`/research/${runId}`);
  },
  /** Stream progress + token events for a run over SSE. */
  streamEvents(runId: string, options: Omit<StreamOptions<ResearchEvent>, "method" | "body">) {
    return streamSSE<ResearchEvent>(`/research/${runId}/events`, { ...options, method: "GET" });
  },
  resume(runId: string, input: { action: "approve" | "reject"; feedback?: string }) {
    return request<ResearchRun>(`/research/${runId}/resume`, { method: "POST", body: input });
  },
  trace(runId: string) {
    return request<ExecutionTrace>(`/research/${runId}/trace`);
  },
};

export const conversationsApi = {
  create(
    workspaceId: string,
    input: { title?: string; document_ids?: string[] | null },
  ) {
    return request<Conversation>(`/workspaces/${workspaceId}/conversations`, {
      method: "POST",
      body: input,
    });
  },
  list(workspaceId: string, params?: ListParams) {
    return request<Paginated<Conversation>>(`/workspaces/${workspaceId}/conversations`, {
      query: { ...params },
    });
  },
  get(id: string) {
    return request<ConversationDetail>(`/conversations/${id}`);
  },
  /** Send a message and stream the cited answer over SSE. */
  sendMessage(
    id: string,
    content: string,
    options: Omit<StreamOptions<ChatStreamEvent>, "method" | "body">,
    /** Optional document scope for this message; null/omitted = whole workspace. */
    extra?: { document_ids?: string[] | null },
  ) {
    return streamSSE<ChatStreamEvent>(`/conversations/${id}/messages`, {
      ...options,
      method: "POST",
      body: { content, ...extra },
    });
  },
  remove(id: string) {
    return request<void>(`/conversations/${id}`, { method: "DELETE" });
  },
};

export const capabilitiesApi = {
  summarize(documentId: string, input: { style?: "brief" | "detailed" } = {}) {
    return request<CapabilityResult>(`/documents/${documentId}/summarize`, {
      method: "POST",
      body: input,
    });
  },
  compare(workspaceId: string, input: { document_ids: string[]; aspects?: string[] }) {
    return request<CapabilityResult>(`/workspaces/${workspaceId}/compare`, {
      method: "POST",
      body: input,
    });
  },
  keyPoints(documentId: string) {
    return request<CapabilityResult>(`/documents/${documentId}/key-points`, { method: "POST" });
  },
  timeline(documentId: string) {
    return request<CapabilityResult>(`/documents/${documentId}/timeline`, { method: "POST" });
  },
  translate(documentId: string, input: { target_language: string }) {
    return request<CapabilityResult>(`/documents/${documentId}/translate`, {
      method: "POST",
      body: input,
    });
  },
  convert(documentId: string, input: { target_format: "markdown" | "docx" | "pdf" }) {
    return request<ConvertResult>(`/documents/${documentId}/convert`, {
      method: "POST",
      body: input,
    });
  },
};

export const reportsApi = {
  list(workspaceId: string, params?: ListParams) {
    return request<Paginated<ReportSummary>>(`/workspaces/${workspaceId}/reports`, {
      query: { ...params },
    });
  },
  get(id: string) {
    return request<Report>(`/reports/${id}`);
  },
  /** Download an exported report as a Blob (markdown|json|html|pdf|docx). */
  async export(id: string, format: "markdown" | "json" | "html" | "pdf" | "docx"): Promise<Blob> {
    const headers: Record<string, string> = {};
    const token = tokenStore.getAccessToken();
    if (token) headers.Authorization = `Bearer ${token}`;
    let res = await fetch(buildUrl(`/reports/${id}/export`, { format }), { headers });
    if (res.status === 401) {
      await refreshTokens();
      const retryToken = tokenStore.getAccessToken();
      if (retryToken) headers.Authorization = `Bearer ${retryToken}`;
      res = await fetch(buildUrl(`/reports/${id}/export`, { format }), { headers });
    }
    if (!res.ok) throw new ApiError(res.status, await readDetail(res));
    return res.blob();
  },
};

export const settingsApi = {
  getLLM() {
    return request<LLMSettings>("/settings/llm");
  },
  updateLLM(input: { provider: string; model: string }) {
    return request<LLMSettings>("/settings/llm", { method: "PUT", body: input });
  },
  providers() {
    return request<ProviderInfo[]>("/settings/providers");
  },
};

export const apiKeysApi = {
  create(input: { name: string; scopes?: string[] }) {
    return request<CreatedApiKey>("/api-keys", { method: "POST", body: input });
  },
  list(params?: ListParams) {
    return request<Paginated<ApiKey>>("/api-keys", { query: { ...params } });
  },
  remove(id: string) {
    return request<void>(`/api-keys/${id}`, { method: "DELETE" });
  },
};

export const billingApi = {
  plans() {
    return request<Plan[]>("/billing/plans");
  },
  subscription() {
    return request<Subscription>("/billing/subscription");
  },
  subscribe(input: { plan_id: string }) {
    return request<Subscription>("/billing/subscription", { method: "POST", body: input });
  },
  usage() {
    return request<Usage>("/billing/usage");
  },
  /** Paddle hosted checkout; throws ApiError(503) when Paddle is not configured. */
  checkout(input: { plan_id: string; org_id?: string }) {
    return request<{ checkout_url: string }>("/billing/checkout", { method: "POST", body: input });
  },
  /** Paddle customer portal; throws ApiError(503) when Paddle is not configured. */
  portal(input: { org_id?: string } = {}) {
    return request<{ portal_url: string }>("/billing/portal", { method: "POST", body: input });
  },
};

export const adminApi = {
  users(params?: ListParams) {
    return request<Paginated<User>>("/admin/users", { query: { ...params } });
  },
  updateUser(id: string, input: { is_active?: boolean; is_superadmin?: boolean }) {
    return request<User>(`/admin/users/${id}`, { method: "PATCH", body: input });
  },
  organizations(params?: ListParams) {
    return request<Paginated<Organization>>("/admin/organizations", { query: { ...params } });
  },
  auditLogs(orgId?: string, params?: ListParams) {
    return request<Paginated<AuditLogEntry>>("/admin/audit-logs", {
      query: { org_id: orgId, ...params },
    });
  },
  usage() {
    return request<Record<string, unknown>>("/admin/usage");
  },
};

export const opsApi = {
  async health(): Promise<{ status: string }> {
    const res = await fetch(`${BACKEND_BASE}/health`);
    if (!res.ok) throw new ApiError(res.status, await readDetail(res));
    return res.json() as Promise<{ status: string }>;
  },
  async ready(): Promise<Record<string, unknown>> {
    const res = await fetch(`${BACKEND_BASE}/ready`);
    if (!res.ok) throw new ApiError(res.status, await readDetail(res));
    return res.json() as Promise<Record<string, unknown>>;
  },
};

export const api = {
  auth: authApi,
  orgs: orgsApi,
  workspaces: workspacesApi,
  folders: foldersApi,
  documents: documentsApi,
  research: researchApi,
  conversations: conversationsApi,
  capabilities: capabilitiesApi,
  reports: reportsApi,
  settings: settingsApi,
  apiKeys: apiKeysApi,
  billing: billingApi,
  admin: adminApi,
  ops: opsApi,
};
