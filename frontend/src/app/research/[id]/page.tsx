"use client";

import { useEffect, useMemo, useRef, useState } from "react";
import Link from "next/link";
import { useParams } from "next/navigation";
import { motion } from "framer-motion";
import {
  AlertTriangle,
  Check,
  CheckCircle2,
  ChevronDown,
  Download,
  FileText,
  Files,
  Loader2,
  ScrollText,
  ThumbsDown,
  ThumbsUp,
} from "lucide-react";

import { api, type ResearchClaim, type ResearchEvent } from "@/lib/api";
import { useReports, useResearchRun, useResearchTrace, useResumeResearch } from "@/lib/hooks";
import {
  currentStepIndex,
  RESEARCH_STEPS,
  stepStates,
  type StepState,
} from "@/lib/research-status";
import { cn, formatDate } from "@/lib/utils";
import { AppShell } from "@/components/layout/app-shell";
import { PageHeader } from "@/components/shared/page-header";
import { EmptyState } from "@/components/shared/empty-state";
import { ErrorState } from "@/components/shared/error-state";
import { Markdown } from "@/components/shared/markdown";
import { CitationRef } from "@/components/shared/citation-viewer";
import { ResearchStatusBadge } from "@/components/shared/status-badge";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import {
  DropdownMenu,
  DropdownMenuContent,
  DropdownMenuItem,
  DropdownMenuLabel,
  DropdownMenuSeparator,
  DropdownMenuTrigger,
} from "@/components/ui/dropdown-menu";
import { Label } from "@/components/ui/label";
import { Skeleton } from "@/components/ui/skeleton";
import { Textarea } from "@/components/ui/textarea";
import { toast } from "@/components/ui/toast";

// ---------------------------------------------------------------------------
// Helpers
// ---------------------------------------------------------------------------

interface LogEvent {
  node?: string;
  message?: string;
  ts: number;
}

function downloadBlob(blob: Blob, filename: string) {
  const url = URL.createObjectURL(blob);
  const a = window.document.createElement("a");
  a.href = url;
  a.download = filename;
  a.click();
  URL.revokeObjectURL(url);
}

const CLAIM_TYPE_VARIANT: Record<string, "secondary" | "outline" | "destructive" | "warning"> = {
  fact: "secondary",
  inference: "outline",
  conflict: "destructive",
  insufficient_evidence: "warning",
};

// ---------------------------------------------------------------------------
// Step timeline
// ---------------------------------------------------------------------------

function StepTimeline({ events, status }: { events: LogEvent[]; status: string }) {
  const seenNodes = useMemo(
    () => events.map((e) => e.node).filter((n): n is string => Boolean(n)),
    [events],
  );
  const furthest = currentStepIndex(seenNodes);
  const states = stepStates(furthest, status);

  const latestMessageFor = (stepKey: string) => {
    const step = RESEARCH_STEPS.find((s) => s.key === stepKey);
    if (!step) return undefined;
    for (let i = events.length - 1; i >= 0; i -= 1) {
      const node = events[i].node?.toLowerCase();
      if (node && step.nodes.some((n) => node === n || node.startsWith(n))) {
        return events[i].message;
      }
    }
    return undefined;
  };

  const iconFor = (state: StepState) =>
    state === "done" ? (
      <span className="flex h-6 w-6 items-center justify-center rounded-full bg-emerald-500/15">
        <Check className="h-3.5 w-3.5 text-emerald-600 dark:text-emerald-400" />
      </span>
    ) : state === "current" ? (
      <span className="flex h-6 w-6 items-center justify-center rounded-full bg-primary/15">
        <span className="h-2.5 w-2.5 animate-pulse rounded-full bg-primary" />
      </span>
    ) : (
      <span className="flex h-6 w-6 items-center justify-center rounded-full border border-muted-foreground/30" />
    );

  return (
    <ol className="space-y-1">
      {RESEARCH_STEPS.map((step, i) => {
        const state = states[i];
        const message = state === "current" ? latestMessageFor(step.key) : undefined;
        return (
          <li key={step.key} className="flex items-start gap-3 py-1.5">
            {iconFor(state)}
            <div className="min-w-0">
              <p
                className={cn(
                  "text-sm",
                  state === "current" && "font-medium",
                  state === "upcoming" && "text-muted-foreground",
                )}
              >
                {step.label}
              </p>
              {message && (
                <p className="truncate text-xs text-muted-foreground" title={message}>
                  {message}
                </p>
              )}
            </div>
          </li>
        );
      })}
    </ol>
  );
}

// ---------------------------------------------------------------------------
// Human review
// ---------------------------------------------------------------------------

function ReviewPanel({ runId, draft }: { runId: string; draft: string }) {
  const resume = useResumeResearch(runId);
  const [rejecting, setRejecting] = useState(false);
  const [feedback, setFeedback] = useState("");

  const act = async (action: "approve" | "reject") => {
    if (action === "reject" && !feedback.trim()) {
      toast({ title: "Feedback is required to reject", variant: "destructive" });
      return;
    }
    try {
      await resume.mutateAsync(
        action === "approve" ? { action } : { action, feedback: feedback.trim() },
      );
      toast({
        title: action === "approve" ? "Draft approved — finalizing" : "Sent back for revision",
        variant: "success",
      });
      setRejecting(false);
    } catch (err) {
      toast({
        title: "Could not submit review",
        description: err instanceof Error ? err.message : undefined,
        variant: "destructive",
      });
    }
  };

  return (
    <Card className="border-amber-500/40 bg-amber-500/5">
      <CardHeader>
        <CardTitle className="flex items-center gap-2 text-base">
          <AlertTriangle className="h-4 w-4 text-amber-600 dark:text-amber-400" />
          Review draft report
        </CardTitle>
        <CardDescription>
          The agents finished a draft. Approve it to finalize, or reject it with feedback for one
          revision cycle.
        </CardDescription>
      </CardHeader>
      <CardContent className="space-y-4">
        <div className="rounded-lg border bg-card p-5">
          <Markdown>{draft}</Markdown>
        </div>

        {rejecting && (
          <div className="space-y-2">
            <Label htmlFor="feedback">Revision feedback</Label>
            <Textarea
              id="feedback"
              rows={4}
              value={feedback}
              onChange={(e) => setFeedback(e.target.value)}
              placeholder="What should the report change? Be specific — the writer agent gets exactly this text."
            />
          </div>
        )}

        <div className="flex flex-wrap items-center gap-2">
          <Button
            onClick={() => act("approve")}
            disabled={resume.isPending}
            className="bg-emerald-600 text-white hover:bg-emerald-600/90"
          >
            {resume.isPending ? <Loader2 className="animate-spin" /> : <ThumbsUp />}
            Approve &amp; finalize
          </Button>
          {rejecting ? (
            <>
              <Button variant="destructive" onClick={() => act("reject")} disabled={resume.isPending}>
                <ThumbsDown /> Reject with feedback
              </Button>
              <Button variant="ghost" onClick={() => setRejecting(false)}>
                Cancel
              </Button>
            </>
          ) : (
            <Button variant="outline" onClick={() => setRejecting(true)}>
              <ThumbsDown /> Reject…
            </Button>
          )}
        </div>
      </CardContent>
    </Card>
  );
}

// ---------------------------------------------------------------------------
// Evidence panel
// ---------------------------------------------------------------------------

function EvidencePanel({ claims }: { claims: ResearchClaim[] }) {
  // Number citations continuously across the whole panel.
  let counter = 0;
  const numbered = claims.map((claim) => ({
    claim,
    citations: claim.citations.map((citation) => ({ citation, index: ++counter })),
  }));

  return (
    <div className="space-y-3">
      {numbered.map(({ claim, citations }, i) => (
        <Card key={i}>
          <CardContent className="space-y-2 pt-4">
            <div className="flex items-start justify-between gap-3">
              <p className="text-sm leading-relaxed">{claim.statement}</p>
              {claim.type && (
                <Badge
                  variant={CLAIM_TYPE_VARIANT[claim.type] ?? "outline"}
                  className="shrink-0 capitalize"
                >
                  {claim.type.replace(/_/g, " ")}
                </Badge>
              )}
            </div>
            {citations.length > 0 && (
              <div className="flex flex-wrap items-center gap-1">
                <span className="text-xs text-muted-foreground">Citations:</span>
                {citations.map(({ citation, index }) => (
                  <CitationRef key={index} citation={citation} index={index} />
                ))}
              </div>
            )}
          </CardContent>
        </Card>
      ))}
    </div>
  );
}

// ---------------------------------------------------------------------------
// Execution trace
// ---------------------------------------------------------------------------

function TraceSection({ runId }: { runId: string }) {
  const [open, setOpen] = useState(false);
  const trace = useResearchTrace(runId, { enabled: open });

  return (
    <Card>
      <CardHeader className="flex flex-row items-center justify-between space-y-0">
        <div>
          <CardTitle className="text-base">Execution trace</CardTitle>
          <CardDescription>Raw graph events captured during the run.</CardDescription>
        </div>
        <Button variant="outline" size="sm" onClick={() => setOpen((v) => !v)}>
          <ChevronDown className={cn("transition-transform", open && "rotate-180")} />
          {open ? "Hide" : "Show"}
        </Button>
      </CardHeader>
      {open && (
        <CardContent>
          {trace.isLoading ? (
            <div className="space-y-2">
              <Skeleton className="h-4 w-full" />
              <Skeleton className="h-4 w-2/3" />
            </div>
          ) : trace.isError ? (
            <p className="text-sm text-muted-foreground">
              Trace unavailable for this run.
              <Button variant="link" size="sm" onClick={() => trace.refetch()}>
                Retry
              </Button>
            </p>
          ) : trace.data ? (
            <div className="space-y-3">
              {trace.data.events.length > 0 && (
                <ul className="max-h-64 space-y-1 overflow-y-auto rounded-md border bg-muted/40 p-3 font-mono text-xs">
                  {trace.data.events.map((event: ResearchEvent, i: number) => (
                    <li key={i} className="truncate" title={event.message}>
                      <span className="text-primary">{event.node ?? event.type}</span>
                      {event.message ? ` — ${event.message}` : ""}
                    </li>
                  ))}
                </ul>
              )}
              <details className="text-xs">
                <summary className="cursor-pointer text-muted-foreground">Raw JSON</summary>
                <pre className="mt-2 max-h-64 overflow-auto rounded-md border bg-muted p-3">
                  {JSON.stringify(trace.data, null, 2)}
                </pre>
              </details>
            </div>
          ) : null}
        </CardContent>
      )}
    </Card>
  );
}

// ---------------------------------------------------------------------------
// Export menu
// ---------------------------------------------------------------------------

function ExportMenu({ run }: { run: { id: string; workspace_id: string; question: string; report_markdown?: string | null; claims?: ResearchClaim[] | null; limitations?: string[] | null } }) {
  const reports = useReports(run.workspace_id);
  // Runs and reports are separate resources; match by question to find the
  // backend-exportable report for server-side formats (html/pdf/docx).
  const matchingReport = useMemo(
    () => reports.data?.items.find((r) => r.question === run.question || r.title === run.question),
    [reports.data, run.question],
  );

  const exportLocal = (format: "markdown" | "json") => {
    try {
      if (format === "markdown") {
        downloadBlob(
          new Blob([run.report_markdown ?? ""], { type: "text/markdown" }),
          `research-${run.id}.md`,
        );
      } else {
        downloadBlob(
          new Blob([JSON.stringify(run, null, 2)], { type: "application/json" }),
          `research-${run.id}.json`,
        );
      }
    } catch {
      toast({ title: "Export failed", variant: "destructive" });
    }
  };

  const exportRemote = async (format: "html" | "pdf" | "docx") => {
    if (!matchingReport) return;
    try {
      const blob = await api.reports.export(matchingReport.id, format);
      downloadBlob(blob, `research-${run.id}.${format}`);
    } catch (err) {
      toast({
        title: `Could not export ${format.toUpperCase()}`,
        description: err instanceof Error ? err.message : undefined,
        variant: "destructive",
      });
    }
  };

  return (
    <DropdownMenu>
      <DropdownMenuTrigger asChild>
        <Button variant="outline">
          <Download /> Export
        </Button>
      </DropdownMenuTrigger>
      <DropdownMenuContent align="end">
        <DropdownMenuLabel>From this run</DropdownMenuLabel>
        <DropdownMenuItem onClick={() => exportLocal("markdown")}>Markdown (.md)</DropdownMenuItem>
        <DropdownMenuItem onClick={() => exportLocal("json")}>JSON (.json)</DropdownMenuItem>
        <DropdownMenuSeparator />
        <DropdownMenuLabel>Rendered by the server</DropdownMenuLabel>
        {(["html", "pdf", "docx"] as const).map((format) => (
          <DropdownMenuItem
            key={format}
            disabled={!matchingReport}
            title={matchingReport ? undefined : "No published report found for this run yet"}
            onClick={() => void exportRemote(format)}
          >
            {format.toUpperCase()} (.{format})
            {!matchingReport && <span className="ml-2 text-xs text-muted-foreground">unavailable</span>}
          </DropdownMenuItem>
        ))}
      </DropdownMenuContent>
    </DropdownMenu>
  );
}

// ---------------------------------------------------------------------------
// Page
// ---------------------------------------------------------------------------

export default function ResearchRunPage() {
  const params = useParams<{ id: string }>();
  const runId = params.id;
  const run = useResearchRun(runId);

  const [events, setEvents] = useState<LogEvent[]>([]);
  const [draftStream, setDraftStream] = useState("");
  const [sseFailed, setSseFailed] = useState(false);
  const seenNodesRef = useRef(new Set<string>());

  const status = run.data?.status;

  // Live progress via SSE; React Query polling (built into useResearchRun) is
  // the graceful fallback when the stream cannot be established.
  useEffect(() => {
    if (status !== "pending" && status !== "running") return;
    const controller = new AbortController();
    api.research
      .streamEvents(runId, {
        signal: controller.signal,
        onEvent: (event) => {
          // Report-writer tokens stream live; keep them out of the node log.
          if (event.type === "report_token") {
            const text = typeof event.text === "string" ? event.text : "";
            if (text) setDraftStream((prev) => (prev + text).slice(-6000));
            return;
          }
          if (event.node) seenNodesRef.current.add(event.node);
          setEvents((prev) =>
            [...prev, { node: event.node, message: event.message, ts: Date.now() }].slice(-100),
          );
        },
      })
      .catch(() => {
        if (!controller.signal.aborted) setSseFailed(true);
      });
    return () => controller.abort();
  }, [runId, status]);

  if (run.isLoading) {
    return (
      <AppShell>
        <div className="space-y-6">
          <Skeleton className="h-9 w-2/3" />
          <Skeleton className="h-4 w-40" />
          <div className="grid gap-6 lg:grid-cols-3">
            <Skeleton className="h-80" />
            <Skeleton className="h-80 lg:col-span-2" />
          </div>
        </div>
      </AppShell>
    );
  }

  if (run.isError || !run.data) {
    return (
      <AppShell>
        <ErrorState
          title="Could not load this research run"
          description={run.error instanceof Error ? run.error.message : undefined}
          onRetry={() => run.refetch()}
          retrying={run.isRefetching}
        />
      </AppShell>
    );
  }

  const data = run.data;
  const isActive = data.status === "pending" || data.status === "running";
  const isTerminal = data.status === "completed" || data.status === "partial";

  return (
    <AppShell>
      <div className="space-y-8">
        <PageHeader title={data.question} description={`Started ${formatDate(data.created_at)}`}>
          <ResearchStatusBadge status={data.status} />
          {isTerminal && <ExportMenu run={data} />}
        </PageHeader>

        {data.document_selection?.filenames?.length ? (
          <div className="flex flex-wrap items-center gap-2 text-sm text-muted-foreground">
            <Files className="h-4 w-4 shrink-0" />
            <span>
              Scoped to {data.document_selection.filenames.length} document
              {data.document_selection.filenames.length === 1 ? "" : "s"}:
            </span>
            {data.document_selection.filenames.map((name) => (
              <Badge key={name} variant="secondary" className="font-normal">
                {name}
              </Badge>
            ))}
          </div>
        ) : null}

        {isActive && (
          <motion.div
            initial={{ opacity: 0, y: 8 }}
            animate={{ opacity: 1, y: 0 }}
            className="grid gap-6 lg:grid-cols-3"
          >
            <Card>
              <CardHeader>
                <CardTitle className="text-base">Progress</CardTitle>
                <CardDescription>
                  {sseFailed
                    ? "Live connection lost — polling for updates instead."
                    : "Live from the research agents."}
                </CardDescription>
              </CardHeader>
              <CardContent>
                {events.length === 0 ? (
                  <p className="flex items-center gap-2 text-sm text-muted-foreground">
                    <Loader2 className="h-4 w-4 animate-spin" /> Starting the pipeline…
                  </p>
                ) : (
                  <StepTimeline events={events} status={data.status} />
                )}
              </CardContent>
            </Card>

            <Card className="lg:col-span-2">
              <CardHeader>
                <CardTitle className="text-base">Live event log</CardTitle>
              </CardHeader>
              <CardContent className="space-y-4">
                {events.length === 0 ? (
                  <p className="text-sm text-muted-foreground">Waiting for the first events…</p>
                ) : (
                  <ul className="max-h-72 space-y-1 overflow-y-auto font-mono text-xs text-muted-foreground">
                    {events.slice(-8).map((event, i) => (
                      <li key={i} className="truncate" title={event.message}>
                        <span className="text-primary">{event.node ?? "event"}</span>
                        {event.message ? ` — ${event.message}` : ""}
                      </li>
                    ))}
                  </ul>
                )}
                {draftStream && (
                  <div className="space-y-2">
                    <p className="flex items-center gap-2 text-sm font-medium">
                      <Loader2 className="h-3.5 w-3.5 animate-spin" /> Drafting report…
                    </p>
                    <pre className="max-h-48 overflow-y-auto whitespace-pre-wrap rounded-md border bg-muted/40 p-3 font-mono text-xs text-muted-foreground">
                      {draftStream}
                    </pre>
                  </div>
                )}
              </CardContent>
            </Card>
          </motion.div>
        )}

        {data.status === "awaiting_review" && data.report_markdown && (
          <ReviewPanel runId={runId} draft={data.report_markdown} />
        )}

        {data.status === "failed" && (
          <Card className="border-destructive/40">
            <CardHeader>
              <CardTitle className="flex items-center gap-2 text-base text-destructive">
                <AlertTriangle className="h-4 w-4" /> Run failed
              </CardTitle>
              <CardDescription>
                The pipeline hit an unrecoverable error. Check the trace below for details, or start
                a new run.
              </CardDescription>
            </CardHeader>
            <CardContent>
              <Button asChild>
                <Link href={`/research?workspace=${data.workspace_id}`}>Start a new run</Link>
              </Button>
            </CardContent>
          </Card>
        )}

        {isTerminal && (
          <motion.div initial={{ opacity: 0 }} animate={{ opacity: 1 }} className="space-y-6">
            {data.status === "partial" && (
              <Card className="border-amber-500/40 bg-amber-500/5">
                <CardContent className="flex items-center gap-2 pt-4 text-sm text-amber-700 dark:text-amber-400">
                  <AlertTriangle className="h-4 w-4 shrink-0" />
                  This run completed partially — some sources or steps failed along the way.
                </CardContent>
              </Card>
            )}

            <Card>
              <CardHeader>
                <CardTitle className="flex items-center gap-2 text-base">
                  <ScrollText className="h-4 w-4 text-muted-foreground" /> Report
                </CardTitle>
              </CardHeader>
              <CardContent>
                {data.report_markdown ? (
                  <Markdown>{data.report_markdown}</Markdown>
                ) : (
                  <p className="text-sm text-muted-foreground">No report body was produced.</p>
                )}
              </CardContent>
            </Card>

            {data.limitations && data.limitations.length > 0 && (
              <Card className="border-amber-500/40">
                <CardHeader>
                  <CardTitle className="flex items-center gap-2 text-base">
                    <AlertTriangle className="h-4 w-4 text-amber-600 dark:text-amber-400" />
                    Limitations
                  </CardTitle>
                </CardHeader>
                <CardContent>
                  <ul className="list-disc space-y-1 pl-5 text-sm text-muted-foreground">
                    {data.limitations.map((limitation, i) => (
                      <li key={i}>{limitation}</li>
                    ))}
                  </ul>
                </CardContent>
              </Card>
            )}

            <div className="space-y-3">
              <h2 className="flex items-center gap-2 text-lg font-semibold">
                <FileText className="h-4 w-4 text-muted-foreground" /> Evidence
                {data.claims && <Badge variant="secondary">{data.claims.length} claims</Badge>}
              </h2>
              {data.claims && data.claims.length > 0 ? (
                <EvidencePanel claims={data.claims} />
              ) : (
                <EmptyState
                  title="No structured claims"
                  description="This run did not produce a claim-level evidence pool."
                />
              )}
            </div>
          </motion.div>
        )}

        {(isTerminal || data.status === "failed") && <TraceSection runId={runId} />}

        {data.status === "awaiting_review" && !data.report_markdown && (
          <EmptyState
            icon={CheckCircle2}
            title="Waiting for the draft"
            description="The run is awaiting review but no draft is attached yet — it should appear shortly."
          />
        )}
      </div>
    </AppShell>
  );
}
