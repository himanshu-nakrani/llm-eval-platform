import type {
  EvaluationCaseResult,
  EvaluationDetail,
  PairedOutcome,
  Review,
} from "@/lib/types";

export function evaluationCases(detail: EvaluationDetail): EvaluationCaseResult[] {
  return detail.cases ?? detail.results ?? [];
}

export function armPass(
  result: EvaluationCaseResult,
  arm: "baseline" | "candidate",
): boolean | undefined {
  const explicit = arm === "baseline" ? result.baseline_pass : result.candidate_pass;
  if (typeof explicit === "boolean") {
    return explicit;
  }

  const armResult = result[arm];
  if (typeof armResult?.pass === "boolean") {
    return armResult.pass;
  }
  if (typeof armResult?.passed === "boolean") {
    return armResult.passed;
  }
  return typeof armResult?.value === "boolean" ? armResult.value : undefined;
}

export function pairedOutcome(result: EvaluationCaseResult): PairedOutcome {
  if (result.outcome) {
    return result.outcome;
  }

  const baseline = armPass(result, "baseline");
  const candidate = armPass(result, "candidate");
  if (baseline === undefined || candidate === undefined) {
    return "pending";
  }
  if (candidate && !baseline) {
    return "win";
  }
  if (!candidate && baseline) {
    return "loss";
  }
  return "tie";
}

export function outcomeLabel(outcome: PairedOutcome): string {
  switch (outcome) {
    case "win":
      return "Candidate win";
    case "loss":
      return "Candidate loss";
    case "tie":
      return "Tie";
    case "pending":
      return "Pending evidence";
    case "needs_review":
      return "Needs review";
  }
}

export function passLabel(value: boolean | undefined): string {
  return value === undefined ? "Not reported" : value ? "Pass" : "Fail";
}

export function caseReviews(
  detail: EvaluationDetail,
  result: EvaluationCaseResult,
): Review[] {
  const reviews = new Map<string, Review>();
  for (const review of detail.reviews ?? []) {
    if (review.case_id === result.case_id) {
      reviews.set(review.id, review);
    }
  }
  for (const review of result.reviews ?? []) {
    reviews.set(review.id, review);
  }
  return [...reviews.values()].sort((left, right) =>
    left.created_at.localeCompare(right.created_at),
  );
}
