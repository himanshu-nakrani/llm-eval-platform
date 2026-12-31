import { renderToStaticMarkup } from "react-dom/server";
import { describe, expect, it } from "vitest";

import { CaseResults } from "@/components/case-results";
import type { EvaluationCaseResult, EvaluationDetail } from "@/lib/types";

const arm = {
  app_revision: "app-v1",
  prompt_revision: "prompt-v1",
  model: "model-v1",
  provider_revision: "provider-v1",
  adapter: { type: "fixture", ref: "sha256:fixture" },
} as const;

const reviewResult = {
  case_id: "review-case",
  outcome: "needs_review",
  baseline_pass: false,
  candidate_pass: false,
} satisfies EvaluationCaseResult;

const detail: EvaluationDetail = {
  run_id: "run",
  state: "complete",
  dataset: { id: "dataset", revision: 1 },
  baseline: arm,
  candidate: arm,
  rubric_revision: 1,
  grader_revision: "grader-v1",
  gate: {
    policy_revision: 1,
    tolerance_points: 0,
    mandatory_categories: [],
  },
  cases: [reviewResult],
};

describe("CaseResults paired outcomes", () => {
  it("renders needs_review as a visible warning", () => {
    const html = renderToStaticMarkup(<CaseResults detail={detail} />);

    expect(html).toContain('data-outcome="needs_review"');
    expect(html).toContain("badge-warning");
    expect(html).toContain("Needs review");
  });

  it("distinguishes missing arm evidence from an explicit pending outcome", () => {
    const html = renderToStaticMarkup(
      <CaseResults
        detail={{
          ...detail,
          cases: [
            { case_id: "missing-arm" },
            {
              case_id: "explicit-pending",
              outcome: "pending",
              baseline_pass: false,
              candidate_pass: false,
            },
          ],
        }}
      />,
    );

    expect(html).toContain("Not reported");
    expect(html).toContain("Incomplete pair");
    expect(html).toContain('data-outcome="incomplete"');
    expect(html).toContain("Pending evidence");
    expect(html).toContain('data-outcome="pending"');
  });
});
