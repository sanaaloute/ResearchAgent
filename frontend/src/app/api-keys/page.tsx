"use client";

import { useState } from "react";
import { Check, Copy, KeyRound, Plus } from "lucide-react";

import type { ApiKey, CreatedApiKey } from "@/lib/api";
import { useApiKeys, useCreateApiKey, useDeleteApiKey } from "@/lib/hooks";
import { formatDate } from "@/lib/utils";
import { AppShell } from "@/components/layout/app-shell";
import { PageHeader } from "@/components/shared/page-header";
import { EmptyState } from "@/components/shared/empty-state";
import { ErrorState } from "@/components/shared/error-state";
import { ConfirmDialog } from "@/components/shared/confirm-dialog";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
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
import { toast } from "@/components/ui/toast";

const AVAILABLE_SCOPES = ["read", "research", "chat", "admin"] as const;

function CreateKeyDialog({
  open,
  onOpenChange,
}: {
  open: boolean;
  onOpenChange: (o: boolean) => void;
}) {
  const create = useCreateApiKey();
  const [name, setName] = useState("");
  const [scopes, setScopes] = useState<Set<string>>(new Set());
  const [created, setCreated] = useState<CreatedApiKey | null>(null);
  const [copied, setCopied] = useState(false);

  const close = (next: boolean) => {
    onOpenChange(next);
    if (!next) {
      setName("");
      setScopes(new Set());
      setCreated(null);
      setCopied(false);
    }
  };

  const submit = async () => {
    if (!name.trim()) {
      toast({ title: "Name is required", variant: "destructive" });
      return;
    }
    try {
      const key = await create.mutateAsync({
        name: name.trim(),
        scopes: scopes.size ? Array.from(scopes) : undefined,
      });
      setCreated(key);
    } catch (err) {
      toast({
        title: "Could not create API key",
        description: err instanceof Error ? err.message : undefined,
        variant: "destructive",
      });
    }
  };

  const copy = async () => {
    if (!created) return;
    try {
      await navigator.clipboard.writeText(created.key);
      setCopied(true);
      toast({ title: "Copied to clipboard", variant: "success" });
    } catch {
      toast({ title: "Copy failed — select and copy manually", variant: "destructive" });
    }
  };

  return (
    <Dialog open={open} onOpenChange={close}>
      <DialogContent>
        {created ? (
          <>
            <DialogHeader>
              <DialogTitle>API key created</DialogTitle>
              <DialogDescription>
                Store this key now — it will not be shown again.
              </DialogDescription>
            </DialogHeader>
            <div className="flex items-center gap-2">
              <code className="flex-1 overflow-x-auto rounded-md border bg-muted px-3 py-2 font-mono text-xs">
                {created.key}
              </code>
              <Button variant="outline" size="icon" onClick={copy} aria-label="Copy API key">
                {copied ? <Check className="h-4 w-4 text-emerald-500" /> : <Copy className="h-4 w-4" />}
              </Button>
            </div>
            <DialogFooter>
              <Button onClick={() => close(false)}>Done</Button>
            </DialogFooter>
          </>
        ) : (
          <>
            <DialogHeader>
              <DialogTitle>Create API key</DialogTitle>
              <DialogDescription>
                Use API keys for programmatic access via the <code>X-API-Key</code> header.
              </DialogDescription>
            </DialogHeader>
            <div className="space-y-4">
              <div className="space-y-2">
                <Label htmlFor="key-name">Name</Label>
                <Input
                  id="key-name"
                  value={name}
                  onChange={(e) => setName(e.target.value)}
                  placeholder="e.g. CI pipeline"
                />
              </div>
              <div className="space-y-2">
                <Label>Scopes</Label>
                <div className="space-y-2 rounded-md border p-3">
                  {AVAILABLE_SCOPES.map((scope) => (
                    <div key={scope} className="flex items-center justify-between">
                      <Label htmlFor={`scope-${scope}`} className="font-normal capitalize">
                        {scope}
                      </Label>
                      <Switch
                        id={`scope-${scope}`}
                        checked={scopes.has(scope)}
                        onCheckedChange={(checked) =>
                          setScopes((prev) => {
                            const next = new Set(prev);
                            if (checked) next.add(scope);
                            else next.delete(scope);
                            return next;
                          })
                        }
                      />
                    </div>
                  ))}
                </div>
                <p className="text-xs text-muted-foreground">Leave all unchecked for full access.</p>
              </div>
            </div>
            <DialogFooter>
              <Button variant="outline" onClick={() => close(false)}>
                Cancel
              </Button>
              <Button onClick={submit} disabled={create.isPending}>
                {create.isPending ? "Creating…" : "Create key"}
              </Button>
            </DialogFooter>
          </>
        )}
      </DialogContent>
    </Dialog>
  );
}

export default function ApiKeysPage() {
  const keys = useApiKeys();
  const remove = useDeleteApiKey();
  const [createOpen, setCreateOpen] = useState(false);
  const [revokeTarget, setRevokeTarget] = useState<ApiKey | null>(null);

  return (
    <AppShell>
      <div className="space-y-8">
        <PageHeader title="API Keys" description="Programmatic access to the DeepResearch API.">
          <Button onClick={() => setCreateOpen(true)}>
            <Plus /> Create key
          </Button>
        </PageHeader>

        {keys.isLoading ? (
          <div className="space-y-2">
            {Array.from({ length: 3 }).map((_, i) => (
              <Skeleton key={i} className="h-11 w-full" />
            ))}
          </div>
        ) : keys.isError ? (
          <ErrorState
            title="Could not load API keys"
            description={keys.error instanceof Error ? keys.error.message : undefined}
            onRetry={() => keys.refetch()}
            retrying={keys.isRefetching}
          />
        ) : !keys.data?.items.length ? (
          <EmptyState
            icon={KeyRound}
            title="No API keys yet"
            description="Create a key to call the API from scripts, CI or other tools."
          >
            <Button onClick={() => setCreateOpen(true)}>
              <Plus /> Create key
            </Button>
          </EmptyState>
        ) : (
          <div className="overflow-x-auto rounded-lg border">
            <Table>
              <TableHeader>
                <TableRow>
                  <TableHead>Name</TableHead>
                  <TableHead>Prefix</TableHead>
                  <TableHead>Scopes</TableHead>
                  <TableHead>Created</TableHead>
                  <TableHead>Last used</TableHead>
                  <TableHead className="w-24" />
                </TableRow>
              </TableHeader>
              <TableBody>
                {keys.data.items.map((key) => (
                  <TableRow key={key.id}>
                    <TableCell className="font-medium">{key.name}</TableCell>
                    <TableCell className="font-mono text-xs text-muted-foreground">
                      {key.prefix ?? "—"}
                    </TableCell>
                    <TableCell>
                      {key.scopes.length ? (
                        <span className="flex flex-wrap gap-1">
                          {key.scopes.map((scope) => (
                            <Badge key={scope} variant="secondary" className="capitalize">
                              {scope}
                            </Badge>
                          ))}
                        </span>
                      ) : (
                        <Badge variant="outline">Full access</Badge>
                      )}
                    </TableCell>
                    <TableCell className="whitespace-nowrap text-muted-foreground">
                      {formatDate(key.created_at)}
                    </TableCell>
                    <TableCell className="whitespace-nowrap text-muted-foreground">
                      {key.last_used_at ? formatDate(key.last_used_at) : "Never"}
                    </TableCell>
                    <TableCell>
                      <Button
                        variant="ghost"
                        size="sm"
                        className="text-destructive hover:text-destructive"
                        onClick={() => setRevokeTarget(key)}
                      >
                        Revoke
                      </Button>
                    </TableCell>
                  </TableRow>
                ))}
              </TableBody>
            </Table>
          </div>
        )}
      </div>

      <CreateKeyDialog open={createOpen} onOpenChange={setCreateOpen} />

      <ConfirmDialog
        open={revokeTarget !== null}
        onOpenChange={(open) => !open && setRevokeTarget(null)}
        title={`Revoke "${revokeTarget?.name}"?`}
        description="Any integration using this key will stop working immediately. This cannot be undone."
        confirmLabel="Revoke key"
        destructive
        onConfirm={async () => {
          if (!revokeTarget) return;
          try {
            await remove.mutateAsync(revokeTarget.id);
            toast({ title: "API key revoked", variant: "success" });
          } catch (err) {
            toast({
              title: "Could not revoke key",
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
