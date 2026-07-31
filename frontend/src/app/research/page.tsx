"use client";

import { Suspense, useEffect, useMemo, useState } from "react";
import { useRouter, useSearchParams } from "next/navigation";
import Link from "next/link";
import { ChevronDown, ChevronRight, FileText, Folder as FolderIcon, Globe, Loader2, Search } from "lucide-react";

import { useCreateResearch, useDocuments, useFolders, useResearchRuns } from "@/lib/hooks";
import { buildFolderTree, flattenTree } from "@/lib/folders";
import { formatDate } from "@/lib/utils";
import { AppShell } from "@/components/layout/app-shell";
import { PageHeader } from "@/components/shared/page-header";
import { EmptyState } from "@/components/shared/empty-state";
import { ErrorState } from "@/components/shared/error-state";
import { ResearchStatusBadge } from "@/components/shared/status-badge";
import { WorkspacePicker } from "@/components/shared/workspace-picker";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import { Label } from "@/components/ui/label";
import { Skeleton } from "@/components/ui/skeleton";
import { Switch } from "@/components/ui/switch";
import {
  Table,
  TableBody,
  TableCell,
  TableHead,
  TableHeader,
  TableRow,
} from "@/components/ui/table";
import { Textarea } from "@/components/ui/textarea";
import { toast } from "@/components/ui/toast";

/** Selected research scope; `null` = whole workspace (no scope fields sent). */
interface DocumentScope {
  folderIds: Set<string>;
  documentIds: Set<string>;
}

const EMPTY_SCOPE: DocumentScope = { folderIds: new Set(), documentIds: new Set() };

function RunHistory({ workspaceId }: { workspaceId: string }) {
  const runs = useResearchRuns(workspaceId, { limit: 50 });

  if (runs.isLoading) {
    return (
      <div className="space-y-2">
        {Array.from({ length: 4 }).map((_, i) => (
          <Skeleton key={i} className="h-11 w-full" />
        ))}
      </div>
    );
  }
  if (runs.isError) {
    return (
      <ErrorState
        title="Could not load run history"
        description={runs.error instanceof Error ? runs.error.message : undefined}
        onRetry={() => runs.refetch()}
        retrying={runs.isRefetching}
      />
    );
  }
  if (!runs.data?.items.length) {
    return (
      <EmptyState
        icon={Search}
        title="No runs yet"
        description="Ask your first deep question — the report will appear here."
      />
    );
  }

  return (
    <div className="overflow-x-auto rounded-lg border">
      <Table>
        <TableHeader>
          <TableRow>
            <TableHead>Question</TableHead>
            <TableHead>Status</TableHead>
            <TableHead>Created</TableHead>
          </TableRow>
        </TableHeader>
        <TableBody>
          {runs.data.items.map((run) => (
            <TableRow key={run.id}>
              <TableCell className="max-w-0">
                <Link
                  href={`/research/${run.id}`}
                  className="block truncate font-medium hover:underline"
                  title={run.question}
                >
                  {run.question}
                </Link>
                {run.document_selection?.filenames?.length ? (
                  <p
                    className="truncate text-xs text-muted-foreground"
                    title={run.document_selection.filenames.join(", ")}
                  >
                    Scoped to {run.document_selection.filenames.length} document
                    {run.document_selection.filenames.length === 1 ? "" : "s"}:{" "}
                    {run.document_selection.filenames.join(", ")}
                  </p>
                ) : null}
              </TableCell>
              <TableCell>
                <ResearchStatusBadge status={run.status} />
              </TableCell>
              <TableCell className="whitespace-nowrap text-muted-foreground">
                {formatDate(run.created_at)}
              </TableCell>
            </TableRow>
          ))}
        </TableBody>
      </Table>
    </div>
  );
}

/**
 * Collapsible panel that narrows a run to selected folders/documents.
 * Default ("whole workspace") sends neither `document_ids` nor `folder_ids`.
 */
function DocumentScopePanel({
  workspaceId,
  scope,
  onChange,
}: {
  workspaceId: string;
  scope: DocumentScope | null;
  onChange: (scope: DocumentScope | null) => void;
}) {
  const [open, setOpen] = useState(false);
  const folders = useFolders(workspaceId);
  const documents = useDocuments(workspaceId, { limit: 500 });

  const flatFolders = useMemo(
    () => flattenTree(buildFolderTree(folders.data ?? [])),
    [folders.data],
  );
  const docs = documents.data?.items ?? [];

  const toggleIn = (set: Set<string>, id: string) => {
    const next = new Set(set);
    if (next.has(id)) next.delete(id);
    else next.add(id);
    return next;
  };

  const selectedCount = scope ? scope.folderIds.size + scope.documentIds.size : 0;

  return (
    <div className="rounded-md border">
      <button
        type="button"
        className="flex w-full items-center gap-2 px-3 py-2 text-left text-sm"
        onClick={() => setOpen((o) => !o)}
        aria-expanded={open}
      >
        {open ? (
          <ChevronDown className="h-4 w-4 text-muted-foreground" />
        ) : (
          <ChevronRight className="h-4 w-4 text-muted-foreground" />
        )}
        <FolderIcon className="h-4 w-4 text-muted-foreground" />
        <span className="font-medium">Document scope</span>
        <span className="ml-auto text-xs text-muted-foreground">
          {scope === null ? "Whole workspace" : `${selectedCount} selected`}
        </span>
      </button>

      {open && (
        <div className="space-y-3 border-t p-3">
          <div className="flex items-center justify-between">
            <Label htmlFor="scope-whole" className="text-sm font-normal">
              Whole workspace (all documents)
            </Label>
            <Switch
              id="scope-whole"
              checked={scope === null}
              onCheckedChange={(whole) => onChange(whole ? null : EMPTY_SCOPE)}
            />
          </div>

          {scope !== null && (
            <div className="max-h-64 space-y-0.5 overflow-y-auto pr-1">
              {flatFolders.length === 0 && docs.length === 0 ? (
                <p className="py-2 text-sm text-muted-foreground">
                  {documents.isLoading || folders.isLoading
                    ? "Loading documents…"
                    : "No documents in this workspace yet."}
                </p>
              ) : (
                <>
                  {flatFolders.map(({ node, depth }) => (
                    <label
                      key={node.id}
                      className="flex cursor-pointer items-center gap-2 rounded px-1 py-1 text-sm hover:bg-muted"
                      style={{ paddingLeft: 4 + depth * 14 }}
                    >
                      <input
                        type="checkbox"
                        className="h-4 w-4 accent-primary"
                        checked={scope.folderIds.has(node.id)}
                        onChange={() =>
                          onChange({ ...scope, folderIds: toggleIn(scope.folderIds, node.id) })
                        }
                      />
                      <FolderIcon className="h-4 w-4 shrink-0 text-muted-foreground" />
                      <span className="truncate">{node.name}</span>
                      <span className="ml-auto shrink-0 text-xs text-muted-foreground">
                        whole folder
                      </span>
                    </label>
                  ))}
                  {docs.map((doc) => (
                    <label
                      key={doc.id}
                      className="flex cursor-pointer items-center gap-2 rounded px-1 py-1 text-sm hover:bg-muted"
                    >
                      <input
                        type="checkbox"
                        className="h-4 w-4 accent-primary"
                        checked={scope.documentIds.has(doc.id)}
                        onChange={() =>
                          onChange({ ...scope, documentIds: toggleIn(scope.documentIds, doc.id) })
                        }
                      />
                      <FileText className="h-4 w-4 shrink-0 text-muted-foreground" />
                      <span className="truncate">{doc.filename}</span>
                    </label>
                  ))}
                </>
              )}
            </div>
          )}

          {scope !== null && (
            <p className="text-xs text-muted-foreground">
              Checked folders include every document they contain; checked documents are added
              individually. Leave everything unchecked to use the whole workspace.
            </p>
          )}
        </div>
      )}
    </div>
  );
}

function ResearchPageInner() {
  const router = useRouter();
  const searchParams = useSearchParams();
  const [workspaceId, setWorkspaceId] = useState(searchParams.get("workspace") ?? "");
  const [question, setQuestion] = useState("");
  const [useInternet, setUseInternet] = useState(false);
  const [scope, setScope] = useState<DocumentScope | null>(null);
  const create = useCreateResearch(workspaceId);

  // A scope only makes sense within its own workspace.
  useEffect(() => setScope(null), [workspaceId]);

  const submit = async () => {
    if (!workspaceId) {
      toast({ title: "Select a workspace first", variant: "destructive" });
      return;
    }
    if (question.trim().length < 10) {
      toast({
        title: "Question too short",
        description: "Give the research agents at least 10 characters to work with.",
        variant: "destructive",
      });
      return;
    }
    // Empty custom selection = whole workspace (send neither field).
    const documentIds = scope && scope.documentIds.size > 0 ? [...scope.documentIds] : null;
    const folderIds = scope && scope.folderIds.size > 0 ? [...scope.folderIds] : null;
    try {
      const run = await create.mutateAsync({
        question: question.trim(),
        use_internet: useInternet,
        document_ids: documentIds,
        folder_ids: folderIds,
      });
      router.push(`/research/${run.id}`);
    } catch (err) {
      toast({
        title: "Could not start the run",
        description: err instanceof Error ? err.message : undefined,
        variant: "destructive",
      });
    }
  };

  return (
    <AppShell>
      <div className="space-y-8">
        <PageHeader
          title="Research"
          description="Deep, multi-agent research over your documents — every claim cited."
        />

        <div className="grid gap-6 lg:grid-cols-5">
          <Card className="lg:col-span-2">
            <CardHeader>
              <CardTitle className="text-base">New research run</CardTitle>
              <CardDescription>
                The agents plan, retrieve, cross-examine and write a cited report.
              </CardDescription>
            </CardHeader>
            <CardContent className="space-y-4">
              <div className="space-y-2">
                <Label>Workspace</Label>
                <WorkspacePicker value={workspaceId || undefined} onChange={setWorkspaceId} className="w-full" />
              </div>
              <div className="space-y-2">
                <Label htmlFor="question">Research question</Label>
                <Textarea
                  id="question"
                  rows={5}
                  value={question}
                  onChange={(e) => setQuestion(e.target.value)}
                  placeholder="e.g. Compare the security guarantees and SLA terms across all vendor documents."
                />
              </div>
              {workspaceId && (
                <DocumentScopePanel workspaceId={workspaceId} scope={scope} onChange={setScope} />
              )}
              <div className="flex items-center justify-between rounded-md border px-3 py-2">
                <Label htmlFor="use-internet" className="flex items-center gap-2 text-sm font-normal">
                  <Globe className="h-4 w-4 text-muted-foreground" />
                  Search the internet as well
                </Label>
                <Switch id="use-internet" checked={useInternet} onCheckedChange={setUseInternet} />
              </div>
              <Button className="w-full" onClick={submit} disabled={create.isPending}>
                {create.isPending ? (
                  <>
                    <Loader2 className="animate-spin" /> Starting…
                  </>
                ) : (
                  <>
                    <Search /> Start research
                  </>
                )}
              </Button>
            </CardContent>
          </Card>

          <Card className="lg:col-span-3">
            <CardHeader>
              <CardTitle className="text-base">Run history</CardTitle>
              <CardDescription>
                {workspaceId ? "Recent runs in the selected workspace." : "Select a workspace to see its runs."}
              </CardDescription>
            </CardHeader>
            <CardContent>
              {workspaceId ? (
                <RunHistory workspaceId={workspaceId} />
              ) : (
                <EmptyState
                  icon={Search}
                  title="No workspace selected"
                  description="Pick a workspace in the form to browse its research history."
                />
              )}
            </CardContent>
          </Card>
        </div>
      </div>
    </AppShell>
  );
}

export default function ResearchPage() {
  return (
    <Suspense
      fallback={
        <div className="space-y-4 p-8">
          <Skeleton className="h-9 w-48" />
          <Skeleton className="h-64 w-full" />
        </div>
      }
    >
      <ResearchPageInner />
    </Suspense>
  );
}
