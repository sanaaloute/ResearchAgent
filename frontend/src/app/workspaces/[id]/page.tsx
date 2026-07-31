"use client";

import { useMemo, useState } from "react";
import Link from "next/link";
import { useParams } from "next/navigation";
import {
  ArrowRight,
  FileText,
  Files,
  MessageSquare,
  ScrollText,
  Search,
  UserPlus,
  Users,
} from "lucide-react";

import {
  useAddWorkspaceMember,
  useConversations,
  useDocuments,
  useOrgMembers,
  useOrgs,
  useRemoveWorkspaceMember,
  useReports,
  useResearchRuns,
  useUpdateWorkspaceMember,
  useWorkspace,
  useWorkspaceMembers,
} from "@/lib/hooks";
import type { WorkspaceRole } from "@/lib/api";
import { formatDate } from "@/lib/utils";
import { AppShell } from "@/components/layout/app-shell";
import { PageHeader } from "@/components/shared/page-header";
import { EmptyState } from "@/components/shared/empty-state";
import { ErrorState } from "@/components/shared/error-state";
import { ConfirmDialog } from "@/components/shared/confirm-dialog";
import { DocumentStatusBadge, ResearchStatusBadge } from "@/components/shared/status-badge";
import { Button } from "@/components/ui/button";
import { Badge } from "@/components/ui/badge";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
} from "@/components/ui/dialog";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import {
  Select,
  SelectContent,
  SelectItem,
  SelectTrigger,
  SelectValue,
} from "@/components/ui/select";
import { Skeleton } from "@/components/ui/skeleton";
import {
  Table,
  TableBody,
  TableCell,
  TableHead,
  TableHeader,
  TableRow,
} from "@/components/ui/table";
import { Tabs, TabsContent, TabsList, TabsTrigger } from "@/components/ui/tabs";
import { toast } from "@/components/ui/toast";

const WORKSPACE_ROLES: WorkspaceRole[] = ["owner", "editor", "viewer"];

function SectionCard({
  icon: Icon,
  title,
  count,
  href,
  linkLabel,
  children,
}: {
  icon: React.ComponentType<{ className?: string }>;
  title: string;
  count?: number;
  href: string;
  linkLabel: string;
  children?: React.ReactNode;
}) {
  return (
    <Card>
      <CardHeader className="flex flex-row items-center justify-between space-y-0 pb-3">
        <div className="flex items-center gap-2">
          <Icon className="h-4 w-4 text-muted-foreground" />
          <CardTitle className="text-base">{title}</CardTitle>
          {count !== undefined && <Badge variant="secondary">{count}</Badge>}
        </div>
        <Button variant="ghost" size="sm" asChild>
          <Link href={href}>
            {linkLabel} <ArrowRight />
          </Link>
        </Button>
      </CardHeader>
      <CardContent>{children}</CardContent>
    </Card>
  );
}

function MembersCard({ workspaceId, orgId, canManage }: { workspaceId: string; orgId: string; canManage: boolean }) {
  const members = useWorkspaceMembers(workspaceId);
  const orgMembers = useOrgMembers(orgId, { enabled: canManage });
  const addMember = useAddWorkspaceMember(workspaceId);
  const updateMember = useUpdateWorkspaceMember(workspaceId);
  const removeMember = useRemoveWorkspaceMember(workspaceId);

  const [addOpen, setAddOpen] = useState(false);
  const [email, setEmail] = useState("");
  const [role, setRole] = useState<WorkspaceRole>("viewer");
  const [removeTarget, setRemoveTarget] = useState<{ user_id: string; full_name: string } | null>(null);

  const mutationError = (err: unknown) =>
    toast({
      title: "Action failed",
      description: err instanceof Error ? err.message : undefined,
      variant: "destructive",
    });

  const submitAdd = async () => {
    const trimmed = email.trim().toLowerCase();
    if (!trimmed) {
      toast({ title: "Email is required", variant: "destructive" });
      return;
    }
    const match = (orgMembers.data?.items ?? []).find((m) => m.email.toLowerCase() === trimmed);
    if (!match) {
      toast({
        title: "Not an organization member",
        description: "Invite them to the organization first, then add them here.",
        variant: "destructive",
      });
      return;
    }
    try {
      await addMember.mutateAsync({ user_id: match.user_id, role });
      toast({ title: "Member added", variant: "success" });
      setAddOpen(false);
      setEmail("");
      setRole("viewer");
    } catch (err) {
      mutationError(err);
    }
  };

  return (
    <Card>
      <CardHeader className="flex flex-row items-center justify-between space-y-0">
        <div className="flex items-center gap-2">
          <Users className="h-4 w-4 text-muted-foreground" />
          <CardTitle className="text-base">Members</CardTitle>
        </div>
        {canManage && (
          <Button size="sm" variant="outline" onClick={() => setAddOpen(true)}>
            <UserPlus /> Add member
          </Button>
        )}
      </CardHeader>
      <CardContent>
        {members.isLoading ? (
          <div className="space-y-2">
            <Skeleton className="h-10 w-full" />
            <Skeleton className="h-10 w-full" />
          </div>
        ) : members.isError ? (
          <ErrorState
            title="Could not load members"
            onRetry={() => members.refetch()}
            retrying={members.isRefetching}
          />
        ) : !members.data?.items.length ? (
          <EmptyState title="No members" description="Only you have access to this workspace." />
        ) : (
          <div className="overflow-x-auto">
            <Table>
              <TableHeader>
                <TableRow>
                  <TableHead>Name</TableHead>
                  <TableHead>Email</TableHead>
                  <TableHead>Role</TableHead>
                  {canManage && <TableHead className="w-24" />}
                </TableRow>
              </TableHeader>
              <TableBody>
                {members.data.items.map((m) => (
                  <TableRow key={m.user_id}>
                    <TableCell className="font-medium">{m.full_name}</TableCell>
                    <TableCell className="text-muted-foreground">{m.email}</TableCell>
                    <TableCell>
                      {canManage && m.role !== "owner" ? (
                        <Select
                          value={m.role}
                          onValueChange={async (value) => {
                            try {
                              await updateMember.mutateAsync({
                                userId: m.user_id,
                                role: value as WorkspaceRole,
                              });
                              toast({ title: "Role updated", variant: "success" });
                            } catch (err) {
                              mutationError(err);
                            }
                          }}
                        >
                          <SelectTrigger className="h-8 w-28 capitalize">
                            <SelectValue />
                          </SelectTrigger>
                          <SelectContent>
                            {WORKSPACE_ROLES.map((r) => (
                              <SelectItem key={r} value={r} className="capitalize">
                                {r}
                              </SelectItem>
                            ))}
                          </SelectContent>
                        </Select>
                      ) : (
                        <Badge variant="secondary" className="capitalize">
                          {m.role}
                        </Badge>
                      )}
                    </TableCell>
                    {canManage && (
                      <TableCell>
                        {m.role !== "owner" && (
                          <Button
                            variant="ghost"
                            size="sm"
                            className="text-destructive hover:text-destructive"
                            onClick={() => setRemoveTarget({ user_id: m.user_id, full_name: m.full_name })}
                          >
                            Remove
                          </Button>
                        )}
                      </TableCell>
                    )}
                  </TableRow>
                ))}
              </TableBody>
            </Table>
          </div>
        )}
      </CardContent>

      <Dialog open={addOpen} onOpenChange={setAddOpen}>
        <DialogContent>
          <DialogHeader>
            <DialogTitle>Add member</DialogTitle>
            <DialogDescription>
              Add an existing organization member to this workspace by email.
            </DialogDescription>
          </DialogHeader>
          <div className="space-y-4">
            <div className="space-y-2">
              <Label htmlFor="member-email">Email</Label>
              <Input
                id="member-email"
                type="email"
                value={email}
                onChange={(e) => setEmail(e.target.value)}
                placeholder="teammate@company.com"
              />
            </div>
            <div className="space-y-2">
              <Label htmlFor="member-role">Role</Label>
              <Select value={role} onValueChange={(v) => setRole(v as WorkspaceRole)}>
                <SelectTrigger id="member-role" className="capitalize">
                  <SelectValue />
                </SelectTrigger>
                <SelectContent>
                  {WORKSPACE_ROLES.map((r) => (
                    <SelectItem key={r} value={r} className="capitalize">
                      {r}
                    </SelectItem>
                  ))}
                </SelectContent>
              </Select>
            </div>
          </div>
          <DialogFooter>
            <Button variant="outline" onClick={() => setAddOpen(false)}>
              Cancel
            </Button>
            <Button onClick={submitAdd} disabled={addMember.isPending}>
              {addMember.isPending ? "Adding…" : "Add member"}
            </Button>
          </DialogFooter>
        </DialogContent>
      </Dialog>

      <ConfirmDialog
        open={removeTarget !== null}
        onOpenChange={(open) => !open && setRemoveTarget(null)}
        title={`Remove ${removeTarget?.full_name}?`}
        description="They will lose access to this workspace."
        confirmLabel="Remove member"
        destructive
        onConfirm={async () => {
          if (!removeTarget) return;
          try {
            await removeMember.mutateAsync(removeTarget.user_id);
            toast({ title: "Member removed", variant: "success" });
          } catch (err) {
            mutationError(err);
            throw err;
          }
        }}
      />
    </Card>
  );
}

export default function WorkspaceDetailPage() {
  const params = useParams<{ id: string }>();
  const id = params.id;

  const workspace = useWorkspace(id);
  const orgs = useOrgs();
  const documents = useDocuments(id);
  const runs = useResearchRuns(id);
  const conversations = useConversations(id);
  const reports = useReports(id);

  const orgName = useMemo(
    () => orgs.data?.items.find((o) => o.id === workspace.data?.org_id)?.name,
    [orgs.data, workspace.data],
  );

  if (workspace.isLoading) {
    return (
      <AppShell>
        <div className="space-y-6">
          <Skeleton className="h-9 w-64" />
          <Skeleton className="h-4 w-96" />
          <Skeleton className="h-10 w-80" />
          <Skeleton className="h-64 w-full" />
        </div>
      </AppShell>
    );
  }

  if (workspace.isError || !workspace.data) {
    return (
      <AppShell>
        <ErrorState
          title="Could not load workspace"
          description={workspace.error instanceof Error ? workspace.error.message : undefined}
          onRetry={() => workspace.refetch()}
          retrying={workspace.isRefetching}
        />
      </AppShell>
    );
  }

  const ws = workspace.data;
  const canManage = ws.role === "owner";

  return (
    <AppShell>
      <div className="space-y-8">
        <PageHeader title={ws.name} description={[orgName, ws.description].filter(Boolean).join(" — ") || undefined}>
          {ws.role && (
            <Badge variant="secondary" className="capitalize">
              {ws.role}
            </Badge>
          )}
        </PageHeader>

        <Tabs defaultValue="documents">
          <TabsList>
            <TabsTrigger value="documents">Documents</TabsTrigger>
            <TabsTrigger value="research">Research</TabsTrigger>
            <TabsTrigger value="chat">Chat</TabsTrigger>
            <TabsTrigger value="reports">Reports</TabsTrigger>
          </TabsList>

          <TabsContent value="documents" className="mt-4">
            <SectionCard
              icon={Files}
              title="Documents"
              count={documents.data?.total}
              href={`/documents?workspace=${id}`}
              linkLabel="Open library"
            >
              {documents.isLoading ? (
                <div className="space-y-2">
                  <Skeleton className="h-8 w-full" />
                  <Skeleton className="h-8 w-full" />
                </div>
              ) : !documents.data?.items.length ? (
                <p className="text-sm text-muted-foreground">
                  No documents yet — upload source files to ground your research.
                </p>
              ) : (
                <ul className="divide-y">
                  {documents.data.items.slice(0, 3).map((d) => (
                    <li key={d.id} className="flex items-center justify-between py-2 text-sm">
                      <span className="flex min-w-0 items-center gap-2">
                        <FileText className="h-4 w-4 shrink-0 text-muted-foreground" />
                        <span className="truncate">{d.filename}</span>
                      </span>
                      <DocumentStatusBadge status={d.status} />
                    </li>
                  ))}
                </ul>
              )}
            </SectionCard>
          </TabsContent>

          <TabsContent value="research" className="mt-4">
            <SectionCard
              icon={Search}
              title="Research runs"
              count={runs.data?.total}
              href={`/research?workspace=${id}`}
              linkLabel="Open research"
            >
              {runs.isLoading ? (
                <div className="space-y-2">
                  <Skeleton className="h-8 w-full" />
                  <Skeleton className="h-8 w-full" />
                </div>
              ) : !runs.data?.items.length ? (
                <p className="text-sm text-muted-foreground">
                  No runs yet — ask a deep question about this workspace&apos;s documents.
                </p>
              ) : (
                <ul className="divide-y">
                  {runs.data.items.slice(0, 3).map((r) => (
                    <li key={r.id}>
                      <Link
                        href={`/research/${r.id}`}
                        className="flex items-center justify-between gap-4 py-2 text-sm hover:underline"
                      >
                        <span className="truncate">{r.question}</span>
                        <ResearchStatusBadge status={r.status} />
                      </Link>
                    </li>
                  ))}
                </ul>
              )}
            </SectionCard>
          </TabsContent>

          <TabsContent value="chat" className="mt-4">
            <SectionCard
              icon={MessageSquare}
              title="Conversations"
              count={conversations.data?.total}
              href={`/chat?workspace=${id}`}
              linkLabel="Open chat"
            >
              {conversations.isLoading ? (
                <div className="space-y-2">
                  <Skeleton className="h-8 w-full" />
                  <Skeleton className="h-8 w-full" />
                </div>
              ) : !conversations.data?.items.length ? (
                <p className="text-sm text-muted-foreground">
                  No conversations yet — chat with your documents, every answer cited.
                </p>
              ) : (
                <ul className="divide-y">
                  {conversations.data.items.slice(0, 3).map((c) => (
                    <li key={c.id}>
                      <Link
                        href={`/chat/${c.id}`}
                        className="flex items-center justify-between gap-4 py-2 text-sm hover:underline"
                      >
                        <span className="truncate">{c.title || "Untitled chat"}</span>
                        <span className="text-xs text-muted-foreground">{formatDate(c.created_at)}</span>
                      </Link>
                    </li>
                  ))}
                </ul>
              )}
            </SectionCard>
          </TabsContent>

          <TabsContent value="reports" className="mt-4">
            <SectionCard
              icon={ScrollText}
              title="Reports"
              count={reports.data?.total}
              href={`/reports?workspace=${id}`}
              linkLabel="Open reports"
            >
              {reports.isLoading ? (
                <div className="space-y-2">
                  <Skeleton className="h-8 w-full" />
                  <Skeleton className="h-8 w-full" />
                </div>
              ) : !reports.data?.items.length ? (
                <p className="text-sm text-muted-foreground">
                  No reports yet — complete a research run to generate one.
                </p>
              ) : (
                <ul className="divide-y">
                  {reports.data.items.slice(0, 3).map((r) => (
                    <li key={r.id} className="flex items-center justify-between gap-4 py-2 text-sm">
                      <span className="truncate">{r.title || r.question || "Untitled report"}</span>
                      <span className="text-xs text-muted-foreground">{formatDate(r.created_at)}</span>
                    </li>
                  ))}
                </ul>
              )}
            </SectionCard>
          </TabsContent>
        </Tabs>

        <MembersCard workspaceId={id} orgId={ws.org_id} canManage={canManage} />
      </div>
    </AppShell>
  );
}
