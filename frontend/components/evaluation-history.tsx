import Link from "next/link";

import { EvaluationTable } from "@/components/evaluation-table";
import { EmptyState } from "@/components/ui";
import type { EvaluationSummary } from "@/lib/types";

const decisionFilterOptions = [
  { value: "all", label: "All decisions" },
  { value: "allowed", label: "Allowed" },
  { value: "blocked", label: "Blocked" },
  { value: "needs_review", label: "Needs review" },
  { value: "pending", label: "Pending" },
  { value: "unknown", label: "Unknown or unreported" },
] as const;

const stateFilterOptions = [
  { value: "all", label: "All states" },
  { value: "queued", label: "Queued" },
  { value: "running", label: "Running" },
  { value: "complete", label: "Complete" },
  { value: "failed", label: "Failed" },
] as const;

const knownDecisions: Record<string, true> = {
  allowed: true,
  blocked: true,
  needs_review: true,
  pending: true,
};

type DecisionFilter = (typeof decisionFilterOptions)[number]["value"];
type StateFilter = (typeof stateFilterOptions)[number]["value"];
type SearchParams = Record<string, string | string[] | undefined>;

export interface EvaluationFilterState {
  query: string;
  decision: DecisionFilter;
  state: StateFilter;
}

export function parseEvaluationFilters(params: SearchParams): EvaluationFilterState {
  const queryValue = params.q;
  const decisionValue = params.decision;
  const stateValue = params.state;
  const query = (Array.isArray(queryValue) ? queryValue[0] : queryValue)?.trim() ?? "";
  const requestedDecision = Array.isArray(decisionValue) ? decisionValue[0] : decisionValue;
  const requestedState = Array.isArray(stateValue) ? stateValue[0] : stateValue;
  const decision = decisionFilterOptions.some((option) => option.value === requestedDecision)
    ? requestedDecision as DecisionFilter
    : "all";
  const state = stateFilterOptions.some((option) => option.value === requestedState)
    ? requestedState as StateFilter
    : "all";

  return { query, decision, state };
}

export function filterEvaluationSummaries(
  evaluations: EvaluationSummary[],
  filters: EvaluationFilterState,
): EvaluationSummary[] {
  const query = filters.query.trim().toLowerCase();

  return evaluations.filter((evaluation) => {
    const decision = evaluation.decision ?? "unknown";
    const decisionMatches = filters.decision === "all"
      || (filters.decision === "unknown"
        ? knownDecisions[decision] !== true
        : decision === filters.decision);
    if (!decisionMatches || (filters.state !== "all" && evaluation.state !== filters.state)) {
      return false;
    }
    if (!query) {
      return true;
    }

    const datasetId = evaluation.dataset?.id ?? evaluation.dataset_id ?? "";
    const revision = evaluation.dataset?.revision ?? evaluation.dataset_revision;
    const searchText = `${evaluation.run_id} ${datasetId} ${revision === undefined ? "" : `r${revision}`}`.toLowerCase();
    return searchText.includes(query);
  });
}

export function EvaluationHistory({
  evaluations,
  filters,
}: {
  evaluations: EvaluationSummary[];
  filters: EvaluationFilterState;
}) {
  const filtered = filterEvaluationSummaries(evaluations, filters);
  const hasActiveFilters = Boolean(filters.query) || filters.decision !== "all" || filters.state !== "all";

  return (
    <>
      <form className="panel evaluation-filters" action="/evaluations" method="get" aria-label="Filter evaluation runs">
        <div className="field evaluation-filter-query">
          <label htmlFor="evaluation-filter-query">Search run or dataset</label>
          <input
            id="evaluation-filter-query"
            name="q"
            type="search"
            defaultValue={filters.query}
            placeholder="Run ID, dataset, or r3"
            autoComplete="off"
            spellCheck={false}
          />
        </div>
        <div className="field">
          <label htmlFor="evaluation-filter-decision">Decision</label>
          <select id="evaluation-filter-decision" name="decision" defaultValue={filters.decision}>
            {decisionFilterOptions.map((option) => <option key={option.value} value={option.value}>{option.label}</option>)}
          </select>
        </div>
        <div className="field">
          <label htmlFor="evaluation-filter-state">State</label>
          <select id="evaluation-filter-state" name="state" defaultValue={filters.state}>
            {stateFilterOptions.map((option) => <option key={option.value} value={option.value}>{option.label}</option>)}
          </select>
        </div>
        <div className="filter-actions">
          <button className="button button-primary" type="submit">Apply filters</button>
          {hasActiveFilters ? <Link className="button button-secondary" href="/evaluations">Clear</Link> : null}
        </div>
      </form>
      <p className="filter-result-count">Showing {filtered.length} of {evaluations.length} runs</p>
      {filtered.length > 0 ? (
        <EvaluationTable evaluations={filtered} />
      ) : (
        <EmptyState title="No runs match these filters" href="/evaluations" actionLabel="Clear filters">
          No returned run matches the current search, decision, and state. Clear the filters to restore the full history.
        </EmptyState>
      )}
    </>
  );
}
