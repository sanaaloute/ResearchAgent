"use client";

import { useEffect, useState } from "react";
import { CreditCard, FileText, HardDrive, Search, Users, Zap } from "lucide-react";

import type { Plan, UsageMetric } from "@/lib/api";
import { ApiError, api } from "@/lib/api";
import { usePlans, useSubscription, useUpdateSubscription, useUsage } from "@/lib/hooks";
import { cn, formatBytes, formatDate } from "@/lib/utils";
import { AppShell } from "@/components/layout/app-shell";
import { PageHeader } from "@/components/shared/page-header";
import { ConfirmDialog } from "@/components/shared/confirm-dialog";
import { ErrorState } from "@/components/shared/error-state";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import { Skeleton } from "@/components/ui/skeleton";
import { toast } from "@/components/ui/toast";

function percent(metric: UsageMetric): number {
  if (metric.quota <= 0) return 0;
  return Math.min(100, Math.round((metric.used / metric.quota) * 100));
}

function UsageMeter({
  icon: Icon,
  title,
  used,
  quota,
  format = (n: number) => n.toLocaleString(),
}: {
  icon: React.ComponentType<{ className?: string }>;
  title: string;
  used: number;
  quota: number;
  format?: (n: number) => string;
}) {
  const pct = percent({ used, quota });
  return (
    <Card>
      <CardHeader className="flex flex-row items-center justify-between space-y-0 pb-2">
        <CardDescription className="text-sm font-medium">{title}</CardDescription>
        <Icon className="h-4 w-4 text-muted-foreground" />
      </CardHeader>
      <CardContent className="space-y-2">
        <p className="text-xl font-bold tracking-tight">
          {format(used)} <span className="text-sm font-normal text-muted-foreground">/ {format(quota)}</span>
        </p>
        <div className="h-2 overflow-hidden rounded-full bg-muted">
          <div
            className={cn("h-full rounded-full transition-all", pct >= 90 ? "bg-destructive" : "bg-primary")}
            style={{ width: `${pct}%` }}
          />
        </div>
        <p className="text-xs text-muted-foreground">{pct}% used</p>
      </CardContent>
    </Card>
  );
}

const QUOTA_ROWS: { key: keyof Plan["quotas"]; label: string; format?: (n: number) => string }[] = [
  { key: "documents", label: "Documents" },
  { key: "storage_mb", label: "Storage", format: (mb) => formatBytes(mb * 1024 * 1024) },
  { key: "research_runs_monthly", label: "Research runs / month" },
  { key: "tokens_monthly", label: "Tokens / month", format: (n) => n.toLocaleString() },
  { key: "seats", label: "Seats" },
];

export default function BillingPage() {
  const plans = usePlans();
  const subscription = useSubscription();
  const usage = useUsage();
  const updateSubscription = useUpdateSubscription();
  const [targetPlan, setTargetPlan] = useState<Plan | null>(null);
  const [portalLoading, setPortalLoading] = useState(false);

  const currentPlanId = subscription.data?.plan_id;

  // Feedback after returning from Paddle checkout (?checkout=success|canceled).
  useEffect(() => {
    if (typeof window === "undefined") return;
    const params = new URLSearchParams(window.location.search);
    const checkout = params.get("checkout");
    if (!checkout) return;
    if (checkout === "success") {
      toast({ title: "Checkout complete", description: "Your subscription is being activated.", variant: "success" });
      subscription.refetch();
    } else if (checkout === "canceled") {
      toast({ title: "Checkout canceled", description: "No changes were made to your plan." });
    }
    params.delete("checkout");
    const query = params.toString();
    window.history.replaceState(null, "", window.location.pathname + (query ? `?${query}` : ""));
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  const openBillingPortal = async () => {
    setPortalLoading(true);
    try {
      const { portal_url } = await api.billing.portal();
      window.location.href = portal_url;
    } catch (err) {
      toast({
        title: "Billing portal unavailable",
        description:
          err instanceof ApiError && err.status === 503
            ? "Paddle is not configured on this deployment."
            : err instanceof Error
              ? err.message
              : undefined,
        variant: "destructive",
      });
      setPortalLoading(false);
    }
  };

  const switchPlan = async (plan: Plan) => {
    // Prefer Paddle checkout; fall back to the internal plan change when
    // Paddle is not configured (503).
    try {
      const { checkout_url } = await api.billing.checkout({ plan_id: plan.id });
      window.location.href = checkout_url;
      return;
    } catch (err) {
      if (!(err instanceof ApiError && err.status === 503)) throw err;
    }
    await updateSubscription.mutateAsync({ plan_id: plan.id });
    toast({ title: `Switched to ${plan.name}`, variant: "success" });
  };

  return (
    <AppShell>
      <div className="space-y-8">
        <PageHeader title="Billing" description="Your plan, usage and upgrade options." />

        {/* Current plan */}
        {subscription.isLoading ? (
          <Skeleton className="h-28 w-full" />
        ) : subscription.isError ? (
          <Card>
            <CardHeader>
              <CardTitle className="text-base">No active subscription</CardTitle>
              <CardDescription>
                Your plan has not been initialized yet — pick a plan below to get started.
              </CardDescription>
            </CardHeader>
          </Card>
        ) : subscription.data ? (
          <Card>
            <CardHeader className="flex flex-row items-center justify-between space-y-0">
              <div className="flex items-center gap-3">
                <span className="flex h-10 w-10 items-center justify-center rounded-lg bg-primary/10">
                  <CreditCard className="h-5 w-5 text-primary" />
                </span>
                <div>
                  <CardTitle className="text-lg">
                    {subscription.data.plan_name ?? subscription.data.plan_id}
                  </CardTitle>
                  <CardDescription>
                    {subscription.data.current_period_end
                      ? `Current period ends ${formatDate(subscription.data.current_period_end)}`
                      : "Current billing period"}
                  </CardDescription>
                </div>
              </div>
              <div className="flex items-center gap-2">
                <Button variant="outline" size="sm" onClick={openBillingPortal} disabled={portalLoading}>
                  Manage billing
                </Button>
                <Badge variant={subscription.data.status === "active" ? "success" : "warning"} className="capitalize">
                  {subscription.data.status}
                </Badge>
              </div>
            </CardHeader>
          </Card>
        ) : null}

        {/* Usage meters */}
        <section className="space-y-3">
          <h2 className="text-sm font-semibold text-muted-foreground">Usage this period</h2>
          {usage.isLoading ? (
            <div className="grid gap-4 sm:grid-cols-2 xl:grid-cols-5">
              {Array.from({ length: 5 }).map((_, i) => (
                <Skeleton key={i} className="h-32" />
              ))}
            </div>
          ) : usage.isError ? (
            <ErrorState
              title="Usage unavailable"
              description="We could not load your current usage — this usually means the plan is not initialized yet."
              onRetry={() => usage.refetch()}
              retrying={usage.isRefetching}
            />
          ) : usage.data ? (
            <div className="grid gap-4 sm:grid-cols-2 xl:grid-cols-5">
              <UsageMeter icon={FileText} title="Documents" used={usage.data.documents.used} quota={usage.data.documents.quota} />
              <UsageMeter
                icon={HardDrive}
                title="Storage"
                used={usage.data.storage_mb.used}
                quota={usage.data.storage_mb.quota}
                format={(mb) => formatBytes(mb * 1024 * 1024)}
              />
              <UsageMeter
                icon={Search}
                title="Research runs"
                used={usage.data.research_runs_monthly.used}
                quota={usage.data.research_runs_monthly.quota}
              />
              <UsageMeter
                icon={Zap}
                title="Tokens"
                used={usage.data.tokens_monthly.used}
                quota={usage.data.tokens_monthly.quota}
              />
              <UsageMeter icon={Users} title="Seats" used={usage.data.seats.used} quota={usage.data.seats.quota} />
            </div>
          ) : null}
        </section>

        {/* Plan comparison */}
        <section className="space-y-3">
          <h2 className="text-sm font-semibold text-muted-foreground">Plans</h2>
          {plans.isLoading ? (
            <Skeleton className="h-64 w-full" />
          ) : plans.isError ? (
            <ErrorState
              title="Could not load plans"
              description={plans.error instanceof Error ? plans.error.message : undefined}
              onRetry={() => plans.refetch()}
              retrying={plans.isRefetching}
            />
          ) : plans.data && plans.data.length > 0 ? (
            <div className="overflow-x-auto rounded-lg border">
              <table className="w-full min-w-[640px] border-collapse text-sm">
                <thead>
                  <tr className="border-b bg-muted/50">
                    <th className="px-4 py-3 text-left font-medium" />
                    {plans.data.map((plan) => (
                      <th key={plan.id} className="px-4 py-3 text-left">
                        <div className="flex items-center gap-2">
                          <span className="font-semibold">{plan.name}</span>
                          {plan.id === currentPlanId && <Badge variant="success">Current</Badge>}
                        </div>
                      </th>
                    ))}
                  </tr>
                </thead>
                <tbody>
                  <tr className="border-b">
                    <td className="px-4 py-3 text-muted-foreground">Price</td>
                    {plans.data.map((plan) => (
                      <td key={plan.id} className="px-4 py-3 font-medium">
                        ${plan.price_monthly}
                        <span className="text-xs font-normal text-muted-foreground">/mo</span>
                      </td>
                    ))}
                  </tr>
                  {QUOTA_ROWS.map(({ key, label, format }) => (
                    <tr key={key} className="border-b">
                      <td className="px-4 py-3 text-muted-foreground">{label}</td>
                      {plans.data.map((plan) => (
                        <td key={plan.id} className="px-4 py-3">
                          {format ? format(plan.quotas[key]) : plan.quotas[key].toLocaleString()}
                        </td>
                      ))}
                    </tr>
                  ))}
                  <tr>
                    <td className="px-4 py-3" />
                    {plans.data.map((plan) => (
                      <td key={plan.id} className="px-4 py-3">
                        {plan.id === currentPlanId ? (
                          <Button variant="outline" size="sm" disabled>
                            Current plan
                          </Button>
                        ) : (
                          <Button size="sm" onClick={() => setTargetPlan(plan)}>
                            Choose {plan.name}
                          </Button>
                        )}
                      </td>
                    ))}
                  </tr>
                </tbody>
              </table>
            </div>
          ) : null}
        </section>
      </div>

      <ConfirmDialog
        open={targetPlan !== null}
        onOpenChange={(open) => !open && setTargetPlan(null)}
        title={`Switch to ${targetPlan?.name}?`}
        description="Your subscription changes immediately and usage limits are adjusted to the new plan."
        confirmLabel="Switch plan"
        onConfirm={async () => {
          if (!targetPlan) return;
          try {
            await switchPlan(targetPlan);
          } catch (err) {
            toast({
              title: "Could not change plan",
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
