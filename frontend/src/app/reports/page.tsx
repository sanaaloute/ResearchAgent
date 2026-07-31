"use client";

import { Suspense, useState } from "react";
import Link from "next/link";
import { useRouter, useSearchParams } from "next/navigation";
import { AlertTriangle, Download, Eye, ScrollText } from "lucide-react";

import { api, type ReportSummary } from "@/lib/api";
import { useReport, useReports } from "@/lib/hooks";
import { formatDate } from "@/lib/utils";
import { AppShell } from "@/components/layout/app-shell";
import { PageHeader } from "@/components/shared/page-header";
import { EmptyState } from "@/components/shared/empty-state";
import { ErrorState } from "@/components/shared/error-state";
import { Markdown } from "@/components/shared/markdown";
import { WorkspacePicker, useWorkspaceOptions } from "@/components/shared/workspace-picker";
import { Button } from "@/components/ui/button";
import { Card, CardContent } from "@/components/ui/card";
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogHeader,
  DialogTitle,
} from "@/components/ui/dialog";
import {
  DropdownMenu,
  DropdownMenuContent,
  DropdownMenuItem,
  DropdownMenuTrigger,
} from "@/components/ui/dropdown-menu";
import { Skeleton } from "@/components/ui/skeleton";
import {
  Table,
  TableBody,
  TableCell,
  TableHead,
  TableHeader,
  TableRow,
} from "@/components/ui/table";
import { toast } from "@/components/ui/toast";

const EXPORT_FORMATS = [
  { format: "markdown", label: "Markdown (.md)", ext: "md" },
  { format: "json", label: "JSON (.json)", ext: "json" },
  { format: "html", label: "HTML (.html)", ext: "html" },
  { format: "pdf", label: "PDF (.pdf)", ext: "pdf" },
  { format: "docx", label: "DOCX (.docx)", ext: "docx" },
] as const;

async function exportReport(id: string, format: (typeof EXPORT_FORMATS)[number]["format"], ext: string) {
  try {
    const blob = await api.reports.export(id, format);
    const url = URL.createObjectURL(blob);
    const a = window.document.createElement("a");
    a.href = url;
    a.download = `report-${id}.${ext}`;
    a.click();
    URL.revokeObjectURL(url);
  } catch (err) {
    toast({
      title: "Export failed",
      description: err instanceof Error ? err.message : undefined,
      variant: "destructive",
    });
  }
}

function ReportViewDialog({
  reportId,
  open,
  onOpenChange,
}: {
  reportId: string | null;
  open: boolean;
  onOpenChange: (o: boolean) => void;
}) {
  const report = useReport(reportId ?? "");

  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent className="flex h-[85vh] max-w-4xl flex-col">
        <DialogHeader>
          <DialogTitle>{report.data?.title || report.data?.question || "Report"}</DialogTitle>
          <DialogDescription>
            {report.data ? `${formatDate(report.data.created_at)} — ${report.data.claims?.length ?? 0} claims` : "Loading…"}
          </DialogDescription>
        </DialogHeader>
        <div className="min-h-0 flex-1 overflow-y-auto pr-2">
          {report.isLoading ? (
            <div className="space-y-3">
              <Skeleton className="h-6 w-1/2" />
              <Skeleton className="h-4 w-full" />
              <Skeleton className="h-4 w-full" />
              <Skeleton className="h-4 w-2/3" />
            </div>
          ) : report.isError ? (
            <ErrorState
              title="Could not load the report"
              description={report.error instanceof Error ? report.error.message : undefined}
              onRetry={() => report.refetch()}
              retrying={report.isRefetching}
            />
          ) : report.data ? (
            <div className="space-y-4">
              {report.data.limitations && report.data.limitations.length > 0 && (
                <Card className="border-amber-500/40 bg-amber-500/5">
                  <CardContent className="space-y-1 pt-4 text-sm">
                    <p className="flex items-center gap-2 font-medium text-amber-700 dark:text-amber-400">
                      <AlertTriangle className="h-4 w-4" /> Limitations
                    </p>
                    <ul className="list-disc pl-5 text-muted-foreground">
                      {report.data.limitations.map((l, i) => (
                        <li key={i}>{l}</li>
                      ))}
                    </ul>
                  </CardContent>
                </Card>
              )}
              {report.data.report_markdown ? (
                <Markdown>{report.data.report_markdown}</Markdown>
              ) : (
                <p className="text-sm text-muted-foreground">This report has no body.</p>
              )}
            </div>
          ) : null}
        </div>
      </DialogContent>
    </Dialog>
  );
}

function ReportsTable({ workspaceId, heading }: { workspaceId: string; heading?: string }) {
  const reports = useReports(workspaceId);
  const [viewId, setViewId] = useState<string | null>(null);

  return (
    <section className="space-y-3">
      {heading && <h2 className="text-sm font-semibold text-muted-foreground">{heading}</h2>}
      {reports.isLoading ? (
        <div className="space-y-2">
          {Array.from({ length: 3 }).map((_, i) => (
            <Skeleton key={i} className="h-11 w-full" />
          ))}
        </div>
      ) : reports.isError ? (
        <ErrorState
          title="Could not load reports"
          description={reports.error instanceof Error ? reports.error.message : undefined}
          onRetry={() => reports.refetch()}
          retrying={reports.isRefetching}
        />
      ) : !reports.data?.items.length ? (
        <EmptyState
          icon={ScrollText}
          title="No reports yet"
          description="Complete a research run to generate a cited report."
        >
          <Button variant="outline" asChild>
            <Link href={`/research?workspace=${workspaceId}`}>Start a research run</Link>
          </Button>
        </EmptyState>
      ) : (
        <div className="overflow-x-auto rounded-lg border">
          <Table>
            <TableHeader>
              <TableRow>
                <TableHead>Report</TableHead>
                <TableHead>Created</TableHead>
                <TableHead className="w-40">Actions</TableHead>
              </TableRow>
            </TableHeader>
            <TableBody>
              {reports.data.items.map((r: ReportSummary) => (
                <TableRow key={r.id}>
                  <TableCell className="max-w-0">
                    <span className="block truncate font-medium" title={r.title || r.question}>
                      {r.title || r.question || "Untitled report"}
                    </span>
                  </TableCell>
                  <TableCell className="whitespace-nowrap text-muted-foreground">
                    {formatDate(r.created_at)}
                  </TableCell>
                  <TableCell>
                    <div className="flex items-center gap-1">
                      <Button variant="ghost" size="sm" onClick={() => setViewId(r.id)}>
                        <Eye /> View
                      </Button>
                      <DropdownMenu>
                        <DropdownMenuTrigger asChild>
                          <Button variant="ghost" size="sm">
                            <Download /> Export
                          </Button>
                        </DropdownMenuTrigger>
                        <DropdownMenuContent align="end">
                          {EXPORT_FORMATS.map(({ format, label, ext }) => (
                            <DropdownMenuItem key={format} onClick={() => void exportReport(r.id, format, ext)}>
                              {label}
                            </DropdownMenuItem>
                          ))}
                        </DropdownMenuContent>
                      </DropdownMenu>
                    </div>
                  </TableCell>
                </TableRow>
              ))}
            </TableBody>
          </Table>
        </div>
      )}

      <ReportViewDialog reportId={viewId} open={viewId !== null} onOpenChange={(o) => !o && setViewId(null)} />
    </section>
  );
}

const ALL_WORKSPACES = "__all__";

function ReportsPageInner() {
  const router = useRouter();
  const searchParams = useSearchParams();
  const workspaceParam = searchParams.get("workspace");
  const selected = workspaceParam ?? ALL_WORKSPACES;
  const { options, isLoading } = useWorkspaceOptions();

  return (
    <AppShell>
      <div className="space-y-8">
        <PageHeader title="Reports" description="Every completed research run, ready to read and export.">
          <div className="flex items-center gap-2">
            {selected !== ALL_WORKSPACES ? (
              <WorkspacePicker
                value={selected}
                onChange={(id) => router.replace(`/reports?workspace=${id}`)}
                className="w-72"
              />
            ) : null}
            {selected !== ALL_WORKSPACES && (
              <Button variant="ghost" size="sm" onClick={() => router.replace("/reports")}>
                Show all workspaces
              </Button>
            )}
          </div>
        </PageHeader>

        {selected !== ALL_WORKSPACES ? (
          <ReportsTable workspaceId={selected} />
        ) : isLoading ? (
          <div className="space-y-2">
            {Array.from({ length: 3 }).map((_, i) => (
              <Skeleton key={i} className="h-11 w-full" />
            ))}
          </div>
        ) : options.length === 0 ? (
          <EmptyState
            icon={ScrollText}
            title="No workspaces yet"
            description="Create a workspace and finish a research run to see reports here."
          >
            <Button variant="outline" asChild>
              <Link href="/workspaces">Go to workspaces</Link>
            </Button>
          </EmptyState>
        ) : (
          <div className="space-y-8">
            {options.map((w) => (
              <ReportsTable
                key={w.id}
                workspaceId={w.id}
                heading={w.orgName ? `${w.orgName} / ${w.name}` : w.name}
              />
            ))}
          </div>
        )}
      </div>
    </AppShell>
  );
}

export default function ReportsPage() {
  return (
    <Suspense
      fallback={
        <div className="space-y-4 p-8">
          <Skeleton className="h-9 w-48" />
          <Skeleton className="h-64 w-full" />
        </div>
      }
    >
      <ReportsPageInner />
    </Suspense>
  );
}
