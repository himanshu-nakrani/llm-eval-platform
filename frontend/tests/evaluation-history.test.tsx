import { renderToStaticMarkup } from "react-dom/server";
import { describe, expect, it } from "vitest";

import {
  EvaluationHistory,
  filterEvaluationSummaries,
  parseEvaluationFilters,
  type EvaluationFilterState,
} from "@/components/evaluation-history";
import type { EvaluationSummary } from "@/lib/types";

const evaluations = [
  evaluation({ run_id: "run-allowed", decision: "allowed", dataset: { id: "sourceful-rag", revision: 2 } }),
  evaluation({ run_id: "run-blocked", decision: "blocked", dataset: { id: "sourceful-rag", revision: 3 } }),
  evaluation({ run_id: "run-legacy", state: "failed", decision: undefined, dataset_id: "legacy-set" }),
  evaluation({ run_id: "run-unrecognized", decision: "unexpected" as EvaluationSummary["decision"] }),
];

function evaluation(overrides: Partial<EvaluationSummary>): EvaluationSummary {
  return {
    run_id: "run-default",
    state: "complete",
    decision: "pending",
    created_at: "2026-12-31T12:00:00Z",
    ...overrides,
  };
}

function filters(overrides: Partial<EvaluationFilterState> = {}): EvaluationFilterState {
  return { query: "", decision: "all", state: "all", ...overrides };
}

function ids(values: EvaluationSummary[]): string[] {
  return values.map((value) => value.run_id);
}

describe("evaluation history filters", () => {
  it("normalizes URL parameters and rejects unsupported filter values", () => {
    expect(parseEvaluationFilters({
      q: ["  RUN-1  ", "ignored"],
      decision: "blocked",
      state: ["complete"],
    })).toEqual({ query: "RUN-1", decision: "blocked", state: "complete" });

    expect(parseEvaluationFilters({ decision: "allow", state: "done" })).toEqual({
      query: "",
      decision: "all",
      state: "all",
    });
  });

  it("filters decisions while keeping missing and unrecognized values unknown", () => {
    expect(ids(filterEvaluationSummaries(evaluations, filters({ decision: "allowed" })))).toEqual(["run-allowed"]);
    expect(ids(filterEvaluationSummaries(evaluations, filters({ decision: "unknown" })))).toEqual([
      "run-legacy",
      "run-unrecognized",
    ]);
  });

  it("combines case-insensitive search with state filters", () => {
    expect(ids(filterEvaluationSummaries(evaluations, filters({ query: "R3" })))).toEqual(["run-blocked"]);
    expect(ids(filterEvaluationSummaries(evaluations, filters({ query: "SOURCEFUL" })))).toEqual([
      "run-allowed",
      "run-blocked",
    ]);
    expect(ids(filterEvaluationSummaries(evaluations, filters({ state: "failed" })))).toEqual(["run-legacy"]);
    expect(filterEvaluationSummaries(evaluations, filters({ query: "sourceful", state: "failed" }))).toEqual([]);
  });

  it("renders a labelled GET form, result count, and only matching rows", () => {
    const html = renderToStaticMarkup(
      <EvaluationHistory evaluations={evaluations} filters={filters({ decision: "allowed" })} />,
    );

    expect(html).toContain('action="/evaluations"');
    expect(html).toContain('method="get"');
    expect(html).toContain('for="evaluation-filter-query"');
    expect(html).toContain('for="evaluation-filter-decision"');
    expect(html).toContain('for="evaluation-filter-state"');
    expect(html).toContain("Showing 1 of 4 runs");
    expect(html).toContain("run-allowed");
    expect(html).not.toContain("run-blocked");
    expect(html).toContain("Clear</a>");
  });

  it("offers a clear action instead of an empty table when nothing matches", () => {
    const html = renderToStaticMarkup(
      <EvaluationHistory evaluations={evaluations} filters={filters({ query: "not-present" })} />,
    );

    expect(html).toContain("Showing 0 of 4 runs");
    expect(html).toContain("No runs match these filters");
    expect(html).toContain("Clear filters");
    expect(html).not.toContain("Scrollable evaluation runs");
  });
});
