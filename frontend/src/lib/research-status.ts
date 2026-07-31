/**
 * Pure presentation logic for research-run and document statuses.
 * Kept free of React so it can be unit-tested without a DOM.
 */

import type { DocumentStatus, ResearchStatus } from "./api";

export type BadgeVariant =
  | "default"
  | "secondary"
  | "destructive"
  | "outline"
  | "success"
  | "warning";

export interface StatusMeta {
  label: string;
  variant: BadgeVariant;
  /** True while the run/document is still progressing (spinner shown). */
  isActive: boolean;
  /** True when no further state transitions are expected. */
  isTerminal: boolean;
}

const RESEARCH_STATUS_META: Record<ResearchStatus, StatusMeta> = {
  pending: { label: "Pending", variant: "secondary", isActive: true, isTerminal: false },
  running: { label: "Running", variant: "default", isActive: true, isTerminal: false },
  awaiting_review: {
    label: "Awaiting review",
    variant: "warning",
    isActive: false,
    isTerminal: false,
  },
  completed: { label: "Completed", variant: "success", isActive: false, isTerminal: true },
  partial: { label: "Partial", variant: "warning", isActive: false, isTerminal: true },
  failed: { label: "Failed", variant: "destructive", isActive: false, isTerminal: true },
};

/** Presentation metadata for a research-run status; unknown values degrade gracefully. */
export function researchStatusMeta(status: ResearchStatus | string): StatusMeta {
  return (
    RESEARCH_STATUS_META[status as ResearchStatus] ?? {
      label: status,
      variant: "outline" as const,
      isActive: false,
      isTerminal: false,
    }
  );
}

const DOCUMENT_STATUS_META: Record<DocumentStatus, StatusMeta> = {
  uploaded: { label: "Uploaded", variant: "secondary", isActive: true, isTerminal: false },
  parsing: { label: "Parsing", variant: "default", isActive: true, isTerminal: false },
  ready: { label: "Ready", variant: "success", isActive: false, isTerminal: true },
  failed: { label: "Failed", variant: "destructive", isActive: false, isTerminal: true },
};

export function documentStatusMeta(status: DocumentStatus | string): StatusMeta {
  return (
    DOCUMENT_STATUS_META[status as DocumentStatus] ?? {
      label: status,
      variant: "outline" as const,
      isActive: false,
      isTerminal: false,
    }
  );
}

// ---------------------------------------------------------------------------
// Step timeline
// ---------------------------------------------------------------------------

export interface ResearchStep {
  key: string;
  label: string;
  /** Backend node names that belong to this step (from SSE `node` fields). */
  nodes: string[];
}

/** Ordered pipeline stages shown on the research-run detail page. */
export const RESEARCH_STEPS: ResearchStep[] = [
  { key: "ingest", label: "Load documents", nodes: ["load_documents", "chunk_documents", "build_index", "internet_search"] },
  { key: "plan", label: "Plan subtasks", nodes: ["planner"] },
  { key: "research", label: "Research", nodes: ["research", "merge_evidence"] },
  { key: "verify", label: "Verify evidence", nodes: ["detect_conflicts", "verify_citations"] },
  { key: "draft", label: "Draft report", nodes: ["draft_report"] },
  { key: "quality", label: "Quality check", nodes: ["verify_report"] },
  { key: "review", label: "Human review", nodes: ["human_review"] },
  { key: "finalize", label: "Finalize", nodes: ["finalize"] },
];

/** Resolve a backend node name to a step index, or -1 when unknown. */
export function stepIndexForNode(node: string | undefined | null): number {
  if (!node) return -1;
  const normalized = node.toLowerCase();
  return RESEARCH_STEPS.findIndex((step) =>
    step.nodes.some((n) => normalized === n || normalized.startsWith(n)),
  );
}

/** Highest step index reached so far, given the SSE node names seen. */
export function currentStepIndex(seenNodes: Iterable<string>): number {
  let max = -1;
  for (const node of seenNodes) {
    max = Math.max(max, stepIndexForNode(node));
  }
  return max;
}

export type StepState = "done" | "current" | "upcoming";

/**
 * Derive per-step UI state from the furthest step reached and the run status.
 * Awaiting review pins the timeline at the human-review step; a terminal
 * status marks everything up to finalize done.
 */
export function stepStates(furthestIndex: number, status: ResearchStatus | string): StepState[] {
  const last = RESEARCH_STEPS.length - 1;
  let effective = furthestIndex;
  if (status === "awaiting_review") effective = Math.max(effective, last - 1);
  if (status === "completed" || status === "partial") effective = last;

  return RESEARCH_STEPS.map((_, i) => {
    if (status === "completed" || status === "partial") return "done";
    if (status === "failed") {
      if (i < effective) return "done";
      if (i === effective) return "current";
      return "upcoming";
    }
    if (i < effective) return "done";
    if (i === effective) return "current";
    return "upcoming";
  });
}
