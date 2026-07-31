import { describe, expect, it } from "vitest";

import {
  currentStepIndex,
  documentStatusMeta,
  RESEARCH_STEPS,
  researchStatusMeta,
  stepIndexForNode,
  stepStates,
} from "./research-status";

describe("researchStatusMeta", () => {
  it("marks pending and running as active, non-terminal", () => {
    for (const status of ["pending", "running"] as const) {
      const meta = researchStatusMeta(status);
      expect(meta.isActive).toBe(true);
      expect(meta.isTerminal).toBe(false);
    }
  });

  it("marks awaiting_review as paused (not active, not terminal)", () => {
    const meta = researchStatusMeta("awaiting_review");
    expect(meta.label).toBe("Awaiting review");
    expect(meta.variant).toBe("warning");
    expect(meta.isActive).toBe(false);
    expect(meta.isTerminal).toBe(false);
  });

  it("marks completed/partial/failed as terminal and inactive", () => {
    for (const status of ["completed", "partial", "failed"] as const) {
      const meta = researchStatusMeta(status);
      expect(meta.isActive).toBe(false);
      expect(meta.isTerminal).toBe(true);
    }
  });

  it("degrades gracefully for unknown statuses", () => {
    const meta = researchStatusMeta("mystery");
    expect(meta.label).toBe("mystery");
    expect(meta.variant).toBe("outline");
    expect(meta.isActive).toBe(false);
  });
});

describe("documentStatusMeta", () => {
  it("treats uploaded/parsing as in-progress", () => {
    expect(documentStatusMeta("uploaded").isActive).toBe(true);
    expect(documentStatusMeta("parsing").isActive).toBe(true);
  });

  it("treats ready/failed as terminal", () => {
    expect(documentStatusMeta("ready").isTerminal).toBe(true);
    expect(documentStatusMeta("failed").isTerminal).toBe(true);
    expect(documentStatusMeta("failed").variant).toBe("destructive");
  });
});

describe("stepIndexForNode", () => {
  it("maps known graph nodes to their step", () => {
    expect(stepIndexForNode("planner")).toBe(1);
    expect(stepIndexForNode("draft_report")).toBe(4);
    expect(stepIndexForNode("human_review")).toBe(6);
  });

  it("matches node prefixes (e.g. research fan-out branches)", () => {
    expect(stepIndexForNode("research[0]")).toBe(2);
  });

  it("returns -1 for unknown or missing nodes", () => {
    expect(stepIndexForNode("not_a_node")).toBe(-1);
    expect(stepIndexForNode(undefined)).toBe(-1);
    expect(stepIndexForNode(null)).toBe(-1);
  });
});

describe("currentStepIndex", () => {
  it("returns the furthest step reached", () => {
    expect(currentStepIndex(["load_documents", "planner", "research"])).toBe(2);
    expect(currentStepIndex([])).toBe(-1);
  });
});

describe("stepStates", () => {
  const last = RESEARCH_STEPS.length - 1;

  it("marks steps before the furthest as done and the furthest as current", () => {
    const states = stepStates(2, "running");
    expect(states[0]).toBe("done");
    expect(states[1]).toBe("done");
    expect(states[2]).toBe("current");
    expect(states[3]).toBe("upcoming");
  });

  it("pins awaiting_review at the human-review step", () => {
    const states = stepStates(4, "awaiting_review");
    expect(states[last - 1]).toBe("current");
    expect(states[last]).toBe("upcoming");
  });

  it("marks every step done for terminal success statuses", () => {
    for (const status of ["completed", "partial"]) {
      expect(stepStates(0, status).every((s) => s === "done")).toBe(true);
    }
  });

  it("keeps the failing step current for failed runs", () => {
    const states = stepStates(2, "failed");
    expect(states[2]).toBe("current");
    expect(states[last]).toBe("upcoming");
  });
});
