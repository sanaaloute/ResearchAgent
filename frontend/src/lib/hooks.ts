"use client";

/**
 * React Query hooks for the main API resources.
 * Query keys are centralized in `queryKeys` for predictable invalidation.
 */

import {
  useMutation,
  useQuery,
  useQueryClient,
  type UseQueryOptions,
} from "@tanstack/react-query";
import {
  api,
  type Conversation,
  type ConversationDetail,
  type DocumentListParams,
  type DocumentPreview,
  type ExecutionTrace,
  type Folder,
  type ListParams,
  type OrgMember,
  type Organization,
  type Paginated,
  type Plan,
  type ResearchDocument,
  type ResearchRun,
  type Usage,
  type Workspace,
  type WorkspaceMember,
  type WorkspaceRole,
} from "./api";

export const queryKeys = {
  me: ["me"] as const,
  orgs: ["orgs"] as const,
  orgMembers: (orgId: string) => ["orgs", orgId, "members"] as const,
  workspaces: (orgId?: string) => ["workspaces", orgId ?? "all"] as const,
  workspace: (id: string) => ["workspaces", "detail", id] as const,
  workspaceMembers: (id: string) => ["workspaces", id, "members"] as const,
  folders: (workspaceId: string) => ["folders", workspaceId] as const,
  documents: (workspaceId: string, params?: DocumentListParams) =>
    ["documents", workspaceId, params ?? null] as const,
  document: (id: string) => ["documents", "detail", id] as const,
  documentPreview: (id: string) => ["documents", "preview", id] as const,
  researchRuns: (workspaceId: string) => ["research", "list", workspaceId] as const,
  researchRun: (runId: string) => ["research", runId] as const,
  researchTrace: (runId: string) => ["research", runId, "trace"] as const,
  conversations: (workspaceId: string) => ["conversations", workspaceId] as const,
  conversation: (id: string) => ["conversations", "detail", id] as const,
  reports: (workspaceId: string) => ["reports", workspaceId] as const,
  report: (id: string) => ["reports", "detail", id] as const,
  plans: ["billing", "plans"] as const,
  subscription: ["billing", "subscription"] as const,
  usage: ["billing", "usage"] as const,
  apiKeys: ["api-keys"] as const,
  llmSettings: ["settings", "llm"] as const,
  providers: ["settings", "providers"] as const,
  adminUsers: ["admin", "users"] as const,
  adminOrganizations: ["admin", "organizations"] as const,
  adminAuditLogs: (orgId?: string) => ["admin", "audit-logs", orgId ?? "all"] as const,
  adminUsage: ["admin", "usage"] as const,
};

type QueryOpts<T> = Omit<UseQueryOptions<T, Error>, "queryKey" | "queryFn">;

// ---- Auth / current user ---------------------------------------------------

export function useMe(options?: QueryOpts<Awaited<ReturnType<typeof api.auth.me>>>) {
  return useQuery({
    queryKey: queryKeys.me,
    queryFn: () => api.auth.me(),
    staleTime: 60_000,
    retry: false,
    ...options,
  });
}

// ---- Organizations ---------------------------------------------------------

export function useOrgs(options?: QueryOpts<Paginated<Organization>>) {
  return useQuery({
    queryKey: queryKeys.orgs,
    queryFn: () => api.orgs.list(),
    ...options,
  });
}

export function useOrgMembers(orgId: string, options?: QueryOpts<Paginated<OrgMember>>) {
  return useQuery({
    queryKey: queryKeys.orgMembers(orgId),
    queryFn: () => api.orgs.listMembers(orgId),
    enabled: Boolean(orgId),
    ...options,
  });
}

// ---- Workspaces --------------------------------------------------------------

export function useWorkspaces(orgId?: string, options?: QueryOpts<Paginated<Workspace>>) {
  return useQuery({
    queryKey: queryKeys.workspaces(orgId),
    queryFn: () => api.workspaces.list(orgId),
    ...options,
  });
}

export function useWorkspace(id: string, options?: QueryOpts<Workspace>) {
  return useQuery({
    queryKey: queryKeys.workspace(id),
    queryFn: () => api.workspaces.get(id),
    enabled: Boolean(id),
    ...options,
  });
}

export function useCreateWorkspace() {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: (input: { org_id: string; name: string; description?: string }) =>
      api.workspaces.create(input),
    onSuccess: () => qc.invalidateQueries({ queryKey: ["workspaces"] }),
  });
}

export function useDeleteWorkspace() {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: (id: string) => api.workspaces.remove(id),
    onSuccess: () => qc.invalidateQueries({ queryKey: ["workspaces"] }),
  });
}

// ---- Workspace members -------------------------------------------------------

export function useWorkspaceMembers(id: string, options?: QueryOpts<Paginated<WorkspaceMember>>) {
  return useQuery({
    queryKey: queryKeys.workspaceMembers(id),
    queryFn: () => api.workspaces.listMembers(id),
    enabled: Boolean(id),
    ...options,
  });
}

export function useAddWorkspaceMember(id: string) {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: (input: { user_id: string; role?: WorkspaceRole }) =>
      api.workspaces.addMember(id, input),
    onSuccess: () => qc.invalidateQueries({ queryKey: queryKeys.workspaceMembers(id) }),
  });
}

export function useUpdateWorkspaceMember(id: string) {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: ({ userId, role }: { userId: string; role: WorkspaceRole }) =>
      api.workspaces.updateMember(id, userId, { role }),
    onSuccess: () => qc.invalidateQueries({ queryKey: queryKeys.workspaceMembers(id) }),
  });
}

export function useRemoveWorkspaceMember(id: string) {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: (userId: string) => api.workspaces.removeMember(id, userId),
    onSuccess: () => qc.invalidateQueries({ queryKey: queryKeys.workspaceMembers(id) }),
  });
}

// ---- Folders -----------------------------------------------------------------

export function useFolders(workspaceId: string, options?: QueryOpts<Folder[]>) {
  return useQuery({
    queryKey: queryKeys.folders(workspaceId),
    queryFn: () => api.folders.list(workspaceId),
    enabled: Boolean(workspaceId),
    ...options,
  });
}

export function useCreateFolder(workspaceId: string) {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: (input: { name: string; parent_id?: string | null }) =>
      api.folders.create(workspaceId, input),
    onSuccess: () => qc.invalidateQueries({ queryKey: queryKeys.folders(workspaceId) }),
  });
}

export function useUpdateFolder(workspaceId: string) {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: ({ id, ...input }: { id: string; name?: string; parent_id?: string | null }) =>
      api.folders.update(id, input),
    onSuccess: () => qc.invalidateQueries({ queryKey: queryKeys.folders(workspaceId) }),
  });
}

export function useDeleteFolder(workspaceId: string) {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: (id: string) => api.folders.remove(id),
    onSuccess: () => qc.invalidateQueries({ queryKey: queryKeys.folders(workspaceId) }),
  });
}

// ---- Documents ---------------------------------------------------------------

export function useDocuments(
  workspaceId: string,
  params?: DocumentListParams,
  options?: QueryOpts<Paginated<ResearchDocument>>,
) {
  return useQuery({
    queryKey: queryKeys.documents(workspaceId, params),
    queryFn: () => api.documents.list(workspaceId, params),
    enabled: Boolean(workspaceId),
    // Poll while any document is still being ingested.
    refetchInterval: (query) =>
      query.state.data?.items.some((d) => d.status === "uploaded" || d.status === "parsing")
        ? 3000
        : false,
    ...options,
  });
}

export function useDocument(id: string, options?: QueryOpts<ResearchDocument>) {
  return useQuery({
    queryKey: queryKeys.document(id),
    queryFn: () => api.documents.get(id),
    enabled: Boolean(id),
    ...options,
  });
}

/** Prefix key that matches every document list of a workspace (any filter). */
const documentListsKey = (workspaceId: string) => ["documents", workspaceId] as const;

export function useUploadDocument(workspaceId: string) {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: (file: File) => api.documents.upload(workspaceId, file),
    onSuccess: () => qc.invalidateQueries({ queryKey: documentListsKey(workspaceId) }),
  });
}

export function useMoveDocuments(workspaceId: string) {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: (input: { document_ids: string[]; folder_id: string | null }) =>
      api.documents.move(workspaceId, input),
    onSuccess: () => qc.invalidateQueries({ queryKey: documentListsKey(workspaceId) }),
  });
}

export function useDeleteDocument(workspaceId: string) {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: (id: string) => api.documents.remove(id),
    onSuccess: () => qc.invalidateQueries({ queryKey: documentListsKey(workspaceId) }),
  });
}

export function useReindexDocument(workspaceId: string) {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: (id: string) => api.documents.reindex(id),
    onSuccess: () => qc.invalidateQueries({ queryKey: documentListsKey(workspaceId) }),
  });
}

export function useDocumentPreview(id: string, options?: QueryOpts<DocumentPreview>) {
  return useQuery({
    queryKey: queryKeys.documentPreview(id),
    queryFn: () => api.documents.preview(id),
    enabled: Boolean(id),
    ...options,
  });
}

// ---- Research ----------------------------------------------------------------

export function useResearchRuns(
  workspaceId: string,
  params?: ListParams,
  options?: QueryOpts<Paginated<ResearchRun>>,
) {
  return useQuery({
    queryKey: [...queryKeys.researchRuns(workspaceId), params] as const,
    queryFn: () => api.research.list(workspaceId, params),
    enabled: Boolean(workspaceId),
    ...options,
  });
}

export function useResearchTrace(runId: string, options?: QueryOpts<ExecutionTrace>) {
  return useQuery({
    queryKey: queryKeys.researchTrace(runId),
    queryFn: () => api.research.trace(runId),
    enabled: Boolean(runId),
    retry: false,
    ...options,
  });
}

const ACTIVE_RESEARCH_STATUSES = new Set(["pending", "running", "awaiting_review"]);

export function useResearchRun(runId: string, options?: QueryOpts<ResearchRun>) {
  return useQuery({
    queryKey: queryKeys.researchRun(runId),
    queryFn: () => api.research.get(runId),
    enabled: Boolean(runId),
    refetchInterval: (query) =>
      query.state.data && ACTIVE_RESEARCH_STATUSES.has(query.state.data.status) ? 2000 : false,
    ...options,
  });
}

export function useCreateResearch(workspaceId: string) {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: (input: {
      question: string;
      use_internet?: boolean;
      document_ids?: string[] | null;
      folder_ids?: string[] | null;
    }) => api.research.create(workspaceId, input),
    onSuccess: (run) => qc.setQueryData(queryKeys.researchRun(run.id), run),
  });
}

export function useResumeResearch(runId: string) {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: (input: { action: "approve" | "reject"; feedback?: string }) =>
      api.research.resume(runId, input),
    onSuccess: () => qc.invalidateQueries({ queryKey: queryKeys.researchRun(runId) }),
  });
}

// ---- Conversations -------------------------------------------------------------

export function useConversations(
  workspaceId: string,
  options?: QueryOpts<Paginated<Conversation>>,
) {
  return useQuery({
    queryKey: queryKeys.conversations(workspaceId),
    queryFn: () => api.conversations.list(workspaceId),
    enabled: Boolean(workspaceId),
    ...options,
  });
}

export function useConversation(id: string, options?: QueryOpts<ConversationDetail>) {
  return useQuery({
    queryKey: queryKeys.conversation(id),
    queryFn: () => api.conversations.get(id),
    enabled: Boolean(id),
    ...options,
  });
}

export function useCreateConversation(workspaceId: string) {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: (input: { title?: string; document_ids?: string[] | null }) =>
      api.conversations.create(workspaceId, input),
    onSuccess: () => qc.invalidateQueries({ queryKey: queryKeys.conversations(workspaceId) }),
  });
}

export function useDeleteConversation(workspaceId: string) {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: (id: string) => api.conversations.remove(id),
    onSuccess: () => qc.invalidateQueries({ queryKey: queryKeys.conversations(workspaceId) }),
  });
}

// ---- Reports -------------------------------------------------------------------

export function useReports(workspaceId: string, params?: ListParams) {
  return useQuery({
    queryKey: [...queryKeys.reports(workspaceId), params] as const,
    queryFn: () => api.reports.list(workspaceId, params),
    enabled: Boolean(workspaceId),
  });
}

export function useReport(id: string) {
  return useQuery({
    queryKey: queryKeys.report(id),
    queryFn: () => api.reports.get(id),
    enabled: Boolean(id),
  });
}

// ---- Billing -------------------------------------------------------------------

export function usePlans(options?: QueryOpts<Plan[]>) {
  return useQuery({
    queryKey: queryKeys.plans,
    queryFn: () => api.billing.plans(),
    staleTime: 5 * 60_000,
    ...options,
  });
}

export function useSubscription() {
  return useQuery({
    queryKey: queryKeys.subscription,
    queryFn: () => api.billing.subscription(),
    retry: false,
  });
}

export function useUsage(options?: QueryOpts<Usage>) {
  return useQuery({
    queryKey: queryKeys.usage,
    queryFn: () => api.billing.usage(),
    retry: false,
    ...options,
  });
}

export function useUpdateSubscription() {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: (input: { plan_id: string }) => api.billing.subscribe(input),
    onSuccess: () => {
      qc.invalidateQueries({ queryKey: queryKeys.subscription });
      qc.invalidateQueries({ queryKey: queryKeys.usage });
    },
  });
}

// ---- API keys ------------------------------------------------------------------

export function useApiKeys() {
  return useQuery({
    queryKey: queryKeys.apiKeys,
    queryFn: () => api.apiKeys.list(),
  });
}

export function useCreateApiKey() {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: (input: { name: string; scopes?: string[] }) => api.apiKeys.create(input),
    onSuccess: () => qc.invalidateQueries({ queryKey: queryKeys.apiKeys }),
  });
}

export function useDeleteApiKey() {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: (id: string) => api.apiKeys.remove(id),
    onSuccess: () => qc.invalidateQueries({ queryKey: queryKeys.apiKeys }),
  });
}

// ---- Settings ------------------------------------------------------------------

export function useLLMSettings() {
  return useQuery({
    queryKey: queryKeys.llmSettings,
    queryFn: () => api.settings.getLLM(),
    retry: false,
  });
}

export function useUpdateLLMSettings() {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: (input: Parameters<typeof api.settings.updateLLM>[0]) =>
      api.settings.updateLLM(input),
    onSuccess: () => qc.invalidateQueries({ queryKey: queryKeys.llmSettings }),
  });
}

export function useProviders() {
  return useQuery({
    queryKey: queryKeys.providers,
    queryFn: () => api.settings.providers(),
    staleTime: 5 * 60_000,
  });
}

// ---- Admin (superadmin only) ---------------------------------------------------

export function useAdminUsers(params?: ListParams) {
  return useQuery({
    queryKey: [...queryKeys.adminUsers, params] as const,
    queryFn: () => api.admin.users(params),
  });
}

export function useUpdateAdminUser() {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: ({ id, ...input }: { id: string; is_active?: boolean; is_superadmin?: boolean }) =>
      api.admin.updateUser(id, input),
    onSuccess: () => qc.invalidateQueries({ queryKey: queryKeys.adminUsers }),
  });
}

export function useAdminOrganizations(params?: ListParams) {
  return useQuery({
    queryKey: [...queryKeys.adminOrganizations, params] as const,
    queryFn: () => api.admin.organizations(params),
  });
}

export function useAdminAuditLogs(orgId?: string) {
  return useQuery({
    queryKey: queryKeys.adminAuditLogs(orgId),
    queryFn: () => api.admin.auditLogs(orgId),
  });
}

export function useAdminUsage() {
  return useQuery({
    queryKey: queryKeys.adminUsage,
    queryFn: () => api.admin.usage(),
    retry: false,
  });
}
