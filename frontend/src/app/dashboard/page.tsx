"use client";

import Link from "next/link";
import { ArrowRight, FileText, HardDrive, Search, Users } from "lucide-react";

import { useAuth } from "@/lib/auth";
import { useUsage } from "@/lib/hooks";
import { formatBytes } from "@/lib/utils";
import { AppShell } from "@/components/layout/app-shell";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import { Skeleton } from "@/components/ui/skeleton";

function usagePercent(used: number, quota: number): number {
  if (quota <= 0) return 0;
  return Math.min(100, Math.round((used / quota) * 100));
}

export default function DashboardPage() {
  const { user } = useAuth();
  const usage = useUsage();

  const stats = [
    {
      title: "Documents",
      icon: FileText,
      value: usage.data ? `${usage.data.documents.used} / ${usage.data.documents.quota}` : null,
      percent: usage.data
        ? usagePercent(usage.data.documents.used, usage.data.documents.quota)
        : null,
      hint: "Uploaded source files this period",
    },
    {
      title: "Storage",
      icon: HardDrive,
      value: usage.data
        ? `${formatBytes(usage.data.storage_mb.used * 1024 * 1024)} / ${usage.data.storage_mb.quota} MB`
        : null,
      percent: usage.data
        ? usagePercent(usage.data.storage_mb.used, usage.data.storage_mb.quota)
        : null,
      hint: "Corpus storage in use",
    },
    {
      title: "Research runs",
      icon: Search,
      value: usage.data
        ? `${usage.data.research_runs_monthly.used} / ${usage.data.research_runs_monthly.quota}`
        : null,
      percent: usage.data
        ? usagePercent(usage.data.research_runs_monthly.used, usage.data.research_runs_monthly.quota)
        : null,
      hint: "Deep research runs this month",
    },
    {
      title: "Seats",
      icon: Users,
      value: usage.data ? `${usage.data.seats.used} / ${usage.data.seats.quota}` : null,
      percent: usage.data ? usagePercent(usage.data.seats.used, usage.data.seats.quota) : null,
      hint: "Team members on your plan",
    },
  ];

  return (
    <AppShell>
      <div className="space-y-8">
        <div className="flex flex-wrap items-center justify-between gap-4">
          <div>
            <h1 className="text-2xl font-bold tracking-tight">
              Welcome back{user ? `, ${user.full_name.split(" ")[0]}` : ""}
            </h1>
            <p className="text-sm text-muted-foreground">
              Here is your usage for the current billing period.
            </p>
          </div>
          <Button asChild>
            <Link href="/research">
              New research run <ArrowRight />
            </Link>
          </Button>
        </div>

        <div className="grid gap-4 sm:grid-cols-2 xl:grid-cols-4">
          {usage.isLoading
            ? Array.from({ length: 4 }).map((_, i) => (
                <Card key={i}>
                  <CardHeader className="pb-2">
                    <Skeleton className="h-4 w-24" />
                  </CardHeader>
                  <CardContent className="space-y-3">
                    <Skeleton className="h-8 w-32" />
                    <Skeleton className="h-2 w-full" />
                  </CardContent>
                </Card>
              ))
            : stats.map((stat) => (
                <Card key={stat.title}>
                  <CardHeader className="flex flex-row items-center justify-between pb-2">
                    <CardDescription className="text-sm font-medium">
                      {stat.title}
                    </CardDescription>
                    <stat.icon className="h-4 w-4 text-muted-foreground" />
                  </CardHeader>
                  <CardContent className="space-y-3">
                    <p className="text-2xl font-bold tracking-tight">{stat.value ?? "—"}</p>
                    {stat.percent !== null && (
                      <div className="space-y-1">
                        <div className="h-2 overflow-hidden rounded-full bg-muted">
                          <div
                            className="h-full rounded-full bg-primary transition-all"
                            style={{ width: `${stat.percent}%` }}
                          />
                        </div>
                        <p className="text-xs text-muted-foreground">
                          {stat.percent}% — {stat.hint}
                        </p>
                      </div>
                    )}
                  </CardContent>
                </Card>
              ))}
        </div>

        {usage.isError && (
          <Card>
            <CardHeader>
              <CardTitle className="text-base">Usage unavailable</CardTitle>
              <CardDescription>
                We could not load your current usage. This usually means your plan has not been
                initialized yet — everything else keeps working.
              </CardDescription>
            </CardHeader>
            <CardContent>
              <Button variant="outline" onClick={() => usage.refetch()}>
                Retry
              </Button>
            </CardContent>
          </Card>
        )}

        {usage.data && usage.data.documents.used === 0 && (
          <Card className="border-dashed">
            <CardHeader>
              <CardTitle className="text-base">No documents yet</CardTitle>
              <CardDescription>
                Upload your first source documents to a workspace, then launch a research run to
                get a cited report.
              </CardDescription>
            </CardHeader>
            <CardContent className="flex gap-3">
              <Button variant="outline" asChild>
                <Link href="/workspaces">Create a workspace</Link>
              </Button>
              <Button variant="ghost" asChild>
                <Link href="/documents">Upload documents</Link>
              </Button>
            </CardContent>
          </Card>
        )}
      </div>
    </AppShell>
  );
}
