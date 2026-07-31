"use client";

import { useState } from "react";
import { ShieldAlert } from "lucide-react";

import type { User } from "@/lib/api";
import { useAuth } from "@/lib/auth";
import {
  useAdminAuditLogs,
  useAdminOrganizations,
  useAdminUsage,
  useAdminUsers,
  useUpdateAdminUser,
} from "@/lib/hooks";
import { cn, formatDate } from "@/lib/utils";
import { AppShell } from "@/components/layout/app-shell";
import { PageHeader } from "@/components/shared/page-header";
import { EmptyState } from "@/components/shared/empty-state";
import { ErrorState } from "@/components/shared/error-state";
import { ConfirmDialog } from "@/components/shared/confirm-dialog";
import { Badge } from "@/components/ui/badge";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import {
  Select,
  SelectContent,
  SelectItem,
  SelectTrigger,
  SelectValue,
} from "@/components/ui/select";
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
import { Tabs, TabsContent, TabsList, TabsTrigger } from "@/components/ui/tabs";
import { toast } from "@/components/ui/toast";

// ---------------------------------------------------------------------------
// Users
// ---------------------------------------------------------------------------

function UsersTab() {
  const users = useAdminUsers();
  const update = useUpdateAdminUser();
  const [superadminTarget, setSuperadminTarget] = useState<{ id: string; email: string } | null>(null);
  const [pendingId, setPendingId] = useState<string | null>(null);

  const patch = async (id: string, input: { is_active?: boolean; is_superadmin?: boolean }) => {
    setPendingId(id);
    try {
      await update.mutateAsync({ id, ...input });
      toast({ title: "User updated", variant: "success" });
    } catch (err) {
      toast({
        title: "Could not update user",
        description: err instanceof Error ? err.message : undefined,
        variant: "destructive",
      });
    } finally {
      setPendingId(null);
    }
  };

  if (users.isLoading) {
    return (
      <div className="space-y-2">
        {Array.from({ length: 5 }).map((_, i) => (
          <Skeleton key={i} className="h-11 w-full" />
        ))}
      </div>
    );
  }
  if (users.isError) {
    return (
      <ErrorState
        title="Could not load users"
        description={users.error instanceof Error ? users.error.message : undefined}
        onRetry={() => users.refetch()}
        retrying={users.isRefetching}
      />
    );
  }
  if (!users.data?.items.length) {
    return <EmptyState title="No users" description="No accounts exist yet." />;
  }

  return (
    <>
      <div className="overflow-x-auto rounded-lg border">
        <Table>
          <TableHeader>
            <TableRow>
              <TableHead>Email</TableHead>
              <TableHead>Name</TableHead>
              <TableHead>Joined</TableHead>
              <TableHead>Active</TableHead>
              <TableHead>Superadmin</TableHead>
            </TableRow>
          </TableHeader>
          <TableBody>
            {users.data.items.map((user: User) => (
              <TableRow key={user.id}>
                <TableCell className="font-medium">{user.email}</TableCell>
                <TableCell className="text-muted-foreground">{user.full_name}</TableCell>
                <TableCell className="whitespace-nowrap text-muted-foreground">
                  {formatDate(user.created_at)}
                </TableCell>
                <TableCell>
                  <Switch
                    checked={user.is_active}
                    disabled={pendingId === user.id}
                    onCheckedChange={(checked) => void patch(user.id, { is_active: checked })}
                    aria-label={`${user.is_active ? "Deactivate" : "Activate"} ${user.email}`}
                  />
                </TableCell>
                <TableCell>
                  <Switch
                    checked={user.is_superadmin}
                    disabled={pendingId === user.id}
                    onCheckedChange={(checked) => {
                      if (checked) {
                        setSuperadminTarget({ id: user.id, email: user.email });
                      } else {
                        void patch(user.id, { is_superadmin: false });
                      }
                    }}
                    aria-label={`Toggle superadmin for ${user.email}`}
                  />
                </TableCell>
              </TableRow>
            ))}
          </TableBody>
        </Table>
      </div>

      <ConfirmDialog
        open={superadminTarget !== null}
        onOpenChange={(open) => !open && setSuperadminTarget(null)}
        title={`Grant superadmin to ${superadminTarget?.email}?`}
        description="Superadmins can manage every user, organization and audit log on the platform."
        confirmLabel="Grant superadmin"
        onConfirm={async () => {
          if (!superadminTarget) return;
          await patch(superadminTarget.id, { is_superadmin: true });
        }}
      />
    </>
  );
}

// ---------------------------------------------------------------------------
// Organizations
// ---------------------------------------------------------------------------

function OrganizationsTab() {
  const orgs = useAdminOrganizations();

  if (orgs.isLoading) {
    return (
      <div className="space-y-2">
        {Array.from({ length: 4 }).map((_, i) => (
          <Skeleton key={i} className="h-11 w-full" />
        ))}
      </div>
    );
  }
  if (orgs.isError) {
    return (
      <ErrorState
        title="Could not load organizations"
        description={orgs.error instanceof Error ? orgs.error.message : undefined}
        onRetry={() => orgs.refetch()}
        retrying={orgs.isRefetching}
      />
    );
  }
  if (!orgs.data?.items.length) {
    return <EmptyState title="No organizations" description="No organizations exist yet." />;
  }

  return (
    <div className="overflow-x-auto rounded-lg border">
      <Table>
        <TableHeader>
          <TableRow>
            <TableHead>Name</TableHead>
            <TableHead>Slug</TableHead>
            <TableHead>Created</TableHead>
          </TableRow>
        </TableHeader>
        <TableBody>
          {orgs.data.items.map((org) => (
            <TableRow key={org.id}>
              <TableCell className="font-medium">{org.name}</TableCell>
              <TableCell className="font-mono text-xs text-muted-foreground">{org.slug}</TableCell>
              <TableCell className="whitespace-nowrap text-muted-foreground">
                {formatDate(org.created_at)}
              </TableCell>
            </TableRow>
          ))}
        </TableBody>
      </Table>
    </div>
  );
}

// ---------------------------------------------------------------------------
// Audit logs
// ---------------------------------------------------------------------------

const ALL_ORGS = "__all__";

function AuditLogsTab() {
  const orgs = useAdminOrganizations();
  const [orgFilter, setOrgFilter] = useState(ALL_ORGS);
  const logs = useAdminAuditLogs(orgFilter === ALL_ORGS ? undefined : orgFilter);

  const formatTime = (iso: string) =>
    `${formatDate(iso)} ${new Date(iso).toLocaleTimeString(undefined, { hour: "2-digit", minute: "2-digit" })}`;

  return (
    <div className="space-y-4">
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

      {logs.isLoading ? (
        <div className="space-y-2">
          {Array.from({ length: 6 }).map((_, i) => (
            <Skeleton key={i} className="h-10 w-full" />
          ))}
        </div>
      ) : logs.isError ? (
        <ErrorState
          title="Could not load audit logs"
          description={logs.error instanceof Error ? logs.error.message : undefined}
          onRetry={() => logs.refetch()}
          retrying={logs.isRefetching}
        />
      ) : !logs.data?.items.length ? (
        <EmptyState title="No audit events" description="Actions across the platform will appear here." />
      ) : (
        <div className="overflow-x-auto rounded-lg border">
          <Table>
            <TableHeader>
              <TableRow>
                <TableHead>Time</TableHead>
                <TableHead>Actor</TableHead>
                <TableHead>Action</TableHead>
                <TableHead>Organization</TableHead>
              </TableRow>
            </TableHeader>
            <TableBody>
              {logs.data.items.map((entry) => (
                <TableRow key={entry.id}>
                  <TableCell className="whitespace-nowrap text-muted-foreground">
                    {formatTime(entry.created_at)}
                  </TableCell>
                  <TableCell className="font-medium">{entry.actor_email ?? "—"}</TableCell>
                  <TableCell className="font-mono text-xs">{entry.action}</TableCell>
                  <TableCell className="text-muted-foreground">{entry.org_id ?? "—"}</TableCell>
                </TableRow>
              ))}
            </TableBody>
          </Table>
        </div>
      )}
    </div>
  );
}

// ---------------------------------------------------------------------------
// Usage overview
// ---------------------------------------------------------------------------

function humanize(key: string): string {
  return key
    .replace(/_/g, " ")
    .replace(/\b\w/g, (c) => c.toUpperCase());
}

function UsageTab() {
  const usage = useAdminUsage();

  if (usage.isLoading) {
    return (
      <div className="grid gap-4 sm:grid-cols-2 xl:grid-cols-4">
        {Array.from({ length: 4 }).map((_, i) => (
          <Skeleton key={i} className="h-28" />
        ))}
      </div>
    );
  }
  if (usage.isError) {
    return (
      <ErrorState
        title="Could not load usage overview"
        description={usage.error instanceof Error ? usage.error.message : undefined}
        onRetry={() => usage.refetch()}
        retrying={usage.isRefetching}
      />
    );
  }
  if (!usage.data || Object.keys(usage.data).length === 0) {
    return <EmptyState title="No usage data" description="Platform-wide usage will appear here." />;
  }

  const scalars = Object.entries(usage.data).filter(
    ([, v]) => typeof v === "number" || typeof v === "string",
  );
  const nested = Object.entries(usage.data).filter(
    ([, v]) => v !== null && typeof v === "object" && !Array.isArray(v),
  );

  return (
    <div className="space-y-6">
      {scalars.length > 0 && (
        <div className="grid gap-4 sm:grid-cols-2 xl:grid-cols-4">
          {scalars.map(([key, value]) => (
            <Card key={key}>
              <CardHeader className="pb-2">
                <CardDescription className="text-sm font-medium">{humanize(key)}</CardDescription>
              </CardHeader>
              <CardContent>
                <p className="text-2xl font-bold tracking-tight">
                  {typeof value === "number" ? value.toLocaleString() : String(value)}
                </p>
              </CardContent>
            </Card>
          ))}
        </div>
      )}
      <div className="grid gap-4 sm:grid-cols-2">
        {nested.map(([key, value]) => (
          <Card key={key}>
            <CardHeader className="pb-2">
              <CardTitle className="text-sm">{humanize(key)}</CardTitle>
            </CardHeader>
            <CardContent>
              <dl className="space-y-1 text-sm">
                {Object.entries(value as Record<string, unknown>)
                  .filter(([, v]) => typeof v === "number" || typeof v === "string")
                  .map(([k, v]) => (
                    <div key={k} className="flex items-center justify-between">
                      <dt className="text-muted-foreground">{humanize(k)}</dt>
                      <dd className="font-medium">
                        {typeof v === "number" ? v.toLocaleString() : String(v)}
                      </dd>
                    </div>
                  ))}
              </dl>
            </CardContent>
          </Card>
        ))}
      </div>
    </div>
  );
}

// ---------------------------------------------------------------------------

export default function AdminPage() {
  const { user } = useAuth();

  return (
    <AppShell>
      {user?.is_superadmin ? (
        <div className="space-y-8">
          <PageHeader title="Admin" description="Platform-wide users, organizations and activity." />
          <Tabs defaultValue="users">
            <TabsList>
              <TabsTrigger value="users">Users</TabsTrigger>
              <TabsTrigger value="organizations">Organizations</TabsTrigger>
              <TabsTrigger value="audit">Audit Logs</TabsTrigger>
              <TabsTrigger value="usage">Usage</TabsTrigger>
            </TabsList>
            <TabsContent value="users" className="mt-4">
              <UsersTab />
            </TabsContent>
            <TabsContent value="organizations" className="mt-4">
              <OrganizationsTab />
            </TabsContent>
            <TabsContent value="audit" className="mt-4">
              <AuditLogsTab />
            </TabsContent>
            <TabsContent value="usage" className="mt-4">
              <UsageTab />
            </TabsContent>
          </Tabs>
        </div>
      ) : (
        <EmptyState
          icon={ShieldAlert}
          title="Not authorized"
          description="This area is restricted to platform superadmins."
          className={cn("mt-16")}
        />
      )}
    </AppShell>
  );
}
