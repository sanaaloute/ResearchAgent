"use client";

import { useMemo, useState } from "react";
import Link from "next/link";
import { motion } from "framer-motion";
import { Boxes, FileText, MoreHorizontal, Plus, Trash2 } from "lucide-react";

import { useCreateWorkspace, useDeleteWorkspace, useDocuments, useOrgs, useWorkspaces } from "@/lib/hooks";
import type { Workspace } from "@/lib/api";
import { formatDate } from "@/lib/utils";
import { AppShell } from "@/components/layout/app-shell";
import { PageHeader } from "@/components/shared/page-header";
import { EmptyState } from "@/components/shared/empty-state";
import { ErrorState } from "@/components/shared/error-state";
import { ConfirmDialog } from "@/components/shared/confirm-dialog";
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
import {
  DropdownMenu,
  DropdownMenuContent,
  DropdownMenuItem,
  DropdownMenuSeparator,
  DropdownMenuTrigger,
} from "@/components/ui/dropdown-menu";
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
import { Textarea } from "@/components/ui/textarea";
import { toast } from "@/components/ui/toast";

const ALL_ORGS = "__all__";

function DocumentCount({ workspaceId }: { workspaceId: string }) {
  const docs = useDocuments(workspaceId);
  if (docs.isLoading) return <Skeleton className="h-4 w-20" />;
  return (
    <span className="inline-flex items-center gap-1 text-xs text-muted-foreground">
      <FileText className="h-3 w-3" />
      {docs.data?.total ?? 0} document{docs.data?.total === 1 ? "" : "s"}
    </span>
  );
}

function WorkspaceCard({
  workspace,
  orgName,
  onDelete,
}: {
  workspace: Workspace;
  orgName?: string;
  onDelete: (workspace: Workspace) => void;
}) {
  return (
    <motion.div initial={{ opacity: 0, y: 8 }} animate={{ opacity: 1, y: 0 }} transition={{ duration: 0.25 }}>
      <Card className="group relative h-full transition-colors hover:border-primary/40">
        <Link href={`/workspaces/${workspace.id}`} className="absolute inset-0" aria-label={workspace.name} />
        <CardHeader className="pb-3">
          <div className="flex items-start justify-between gap-2">
            <div className="min-w-0 space-y-1">
              <CardTitle className="truncate text-base">{workspace.name}</CardTitle>
              <CardDescription className="flex flex-wrap items-center gap-2 text-xs">
                {orgName && <span>{orgName}</span>}
                {workspace.role && (
                  <Badge variant="secondary" className="capitalize">
                    {workspace.role}
                  </Badge>
                )}
              </CardDescription>
            </div>
            <DropdownMenu>
              <DropdownMenuTrigger asChild>
                <Button variant="ghost" size="icon" className="relative z-10 -mr-2 -mt-1 h-8 w-8">
                  <MoreHorizontal className="h-4 w-4" />
                  <span className="sr-only">Workspace actions</span>
                </Button>
              </DropdownMenuTrigger>
              <DropdownMenuContent align="end">
                <DropdownMenuItem asChild>
                  <Link href={`/workspaces/${workspace.id}`}>Open</Link>
                </DropdownMenuItem>
                <DropdownMenuItem asChild>
                  <Link href={`/documents?workspace=${workspace.id}`}>Documents</Link>
                </DropdownMenuItem>
                <DropdownMenuSeparator />
                <DropdownMenuItem
                  className="text-destructive focus:text-destructive"
                  onClick={() => onDelete(workspace)}
                >
                  <Trash2 className="mr-2 h-4 w-4" /> Delete
                </DropdownMenuItem>
              </DropdownMenuContent>
            </DropdownMenu>
          </div>
        </CardHeader>
        <CardContent className="space-y-3">
          <p className="line-clamp-2 min-h-10 text-sm text-muted-foreground">
            {workspace.description || "No description."}
          </p>
          <div className="flex items-center justify-between">
            <DocumentCount workspaceId={workspace.id} />
            <span className="text-xs text-muted-foreground">{formatDate(workspace.created_at)}</span>
          </div>
        </CardContent>
      </Card>
    </motion.div>
  );
}

function CreateWorkspaceDialog({ open, onOpenChange }: { open: boolean; onOpenChange: (o: boolean) => void }) {
  const orgs = useOrgs();
  const create = useCreateWorkspace();
  const [orgId, setOrgId] = useState("");
  const [name, setName] = useState("");
  const [description, setDescription] = useState("");

  const reset = () => {
    setOrgId("");
    setName("");
    setDescription("");
  };

  const submit = async () => {
    if (!orgId) {
      toast({ title: "Select an organization", variant: "destructive" });
      return;
    }
    if (!name.trim()) {
      toast({ title: "Name is required", variant: "destructive" });
      return;
    }
    try {
      await create.mutateAsync({
        org_id: orgId,
        name: name.trim(),
        description: description.trim() || undefined,
      });
      toast({ title: "Workspace created", variant: "success" });
      onOpenChange(false);
      reset();
    } catch (err) {
      toast({
        title: "Could not create workspace",
        description: err instanceof Error ? err.message : undefined,
        variant: "destructive",
      });
    }
  };

  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent>
        <DialogHeader>
          <DialogTitle>New workspace</DialogTitle>
          <DialogDescription>
            A workspace groups documents, research runs and chats for one project.
          </DialogDescription>
        </DialogHeader>
        <div className="space-y-4">
          <div className="space-y-2">
            <Label htmlFor="ws-org">Organization</Label>
            <Select value={orgId} onValueChange={setOrgId}>
              <SelectTrigger id="ws-org">
                <SelectValue placeholder="Select an organization" />
              </SelectTrigger>
              <SelectContent>
                {(orgs.data?.items ?? []).map((org) => (
                  <SelectItem key={org.id} value={org.id}>
                    {org.name}
                  </SelectItem>
                ))}
              </SelectContent>
            </Select>
          </div>
          <div className="space-y-2">
            <Label htmlFor="ws-name">Name</Label>
            <Input
              id="ws-name"
              value={name}
              onChange={(e) => setName(e.target.value)}
              placeholder="e.g. Vendor evaluation Q3"
            />
          </div>
          <div className="space-y-2">
            <Label htmlFor="ws-desc">Description (optional)</Label>
            <Textarea
              id="ws-desc"
              value={description}
              onChange={(e) => setDescription(e.target.value)}
              placeholder="What is this workspace for?"
              rows={3}
            />
          </div>
        </div>
        <DialogFooter>
          <Button variant="outline" onClick={() => onOpenChange(false)}>
            Cancel
          </Button>
          <Button onClick={submit} disabled={create.isPending}>
            {create.isPending ? "Creating…" : "Create workspace"}
          </Button>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  );
}

export default function WorkspacesPage() {
  const [orgFilter, setOrgFilter] = useState(ALL_ORGS);
  const [createOpen, setCreateOpen] = useState(false);
  const [deleteTarget, setDeleteTarget] = useState<Workspace | null>(null);

  const orgs = useOrgs();
  const workspaces = useWorkspaces(orgFilter === ALL_ORGS ? undefined : orgFilter);
  const deleteWorkspace = useDeleteWorkspace();

  const orgNameById = useMemo(
    () => new Map((orgs.data?.items ?? []).map((o) => [o.id, o.name])),
    [orgs.data],
  );

  return (
    <AppShell>
      <div className="space-y-8">
        <PageHeader
          title="Workspaces"
          description="Organize documents, research runs and chats by project."
        >
          <Button onClick={() => setCreateOpen(true)}>
            <Plus /> New workspace
          </Button>
        </PageHeader>

        <div className="flex items-center gap-3">
          <Select value={orgFilter} onValueChange={setOrgFilter}>
            <SelectTrigger className="w-64">
              <SelectValue placeholder="Filter by organization" />
            </SelectTrigger>
            <SelectContent>
              <SelectItem value={ALL_ORGS}>All organizations</SelectItem>
              {(orgs.data?.items ?? []).map((org) => (
                <SelectItem key={org.id} value={org.id}>
                  {org.name}
                </SelectItem>
              ))}
            </SelectContent>
          </Select>
        </div>

        {workspaces.isLoading ? (
          <div className="grid gap-4 sm:grid-cols-2 xl:grid-cols-3">
            {Array.from({ length: 6 }).map((_, i) => (
              <Card key={i}>
                <CardHeader className="pb-3">
                  <Skeleton className="h-5 w-40" />
                  <Skeleton className="h-3 w-24" />
                </CardHeader>
                <CardContent className="space-y-3">
                  <Skeleton className="h-10 w-full" />
                  <Skeleton className="h-4 w-32" />
                </CardContent>
              </Card>
            ))}
          </div>
        ) : workspaces.isError ? (
          <ErrorState
            title="Could not load workspaces"
            description={workspaces.error instanceof Error ? workspaces.error.message : undefined}
            onRetry={() => workspaces.refetch()}
            retrying={workspaces.isRefetching}
          />
        ) : !workspaces.data?.items.length ? (
          <EmptyState
            icon={Boxes}
            title="No workspaces yet"
            description="Create your first workspace to upload documents and start researching."
          >
            <Button onClick={() => setCreateOpen(true)}>
              <Plus /> New workspace
            </Button>
          </EmptyState>
        ) : (
          <div className="grid gap-4 sm:grid-cols-2 xl:grid-cols-3">
            {workspaces.data.items.map((w) => (
              <WorkspaceCard
                key={w.id}
                workspace={w}
                orgName={orgNameById.get(w.org_id)}
                onDelete={setDeleteTarget}
              />
            ))}
          </div>
        )}
      </div>

      <CreateWorkspaceDialog open={createOpen} onOpenChange={setCreateOpen} />

      <ConfirmDialog
        open={deleteTarget !== null}
        onOpenChange={(open) => !open && setDeleteTarget(null)}
        title={`Delete "${deleteTarget?.name}"?`}
        description="This removes the workspace and its documents, research runs and chats. This cannot be undone."
        confirmLabel="Delete workspace"
        destructive
        onConfirm={async () => {
          if (!deleteTarget) return;
          try {
            await deleteWorkspace.mutateAsync(deleteTarget.id);
            toast({ title: "Workspace deleted", variant: "success" });
          } catch (err) {
            toast({
              title: "Could not delete workspace",
              description: err instanceof Error ? err.message : undefined,
              variant: "destructive",
            });
            throw err;
          }
        }}
      />
    </AppShell>
  );
}
