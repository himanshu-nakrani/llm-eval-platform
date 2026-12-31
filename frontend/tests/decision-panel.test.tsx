import { renderToStaticMarkup } from "react-dom/server";
import { describe, expect, it } from "vitest";

import { DecisionPanel } from "@/components/decision-panel";
import type {
  ArmPin,
  EvaluationDecision,
  EvaluationDetail,
  FailedRule,
} from "@/lib/types";

const arm: ArmPin = {
  app_revision: "app-v1",
  prompt_revision: "prompt-v1",
  model: "model-v1",
  provider_revision: "provider-v1",
  adapter: { type: "fixture", ref: "fixture-ref" },
};

const detail: EvaluationDetail = {
  run_id: "run-1",
  state: "complete",
  dataset: { id: "dataset-v1", revision: 2 },
  baseline: arm,
  candidate: arm,
  rubric_revision: 1,
  grader_revision: "grader-v1",
  gate: { policy_revision: 1, tolerance_points: 2, mandatory_categories: [] },
};

const safeRule: FailedRule = {
  rule: "safe-scalars",
  threshold: true,
  observed: "needs_review",
  denominator: 1,
  slice: "all",
};

void safeRule;

describe("DecisionPanel failed-rule scalar safety", () => {
  it("renders safe backend scalars and withholds arbitrary or non-finite values", () => {
    const values: unknown[] = [
      true,
      false,
      null,
      0,
      1.25,
      "pass",
      "fail",
      "needs_review",
      "available",
      "raw model output must stay hidden",
      Number.POSITIVE_INFINITY,
      Number.NaN,
    ];
    const decision = {
      run_id: "run-1",
      decision: "blocked",
      state: "complete",
      completed: 1,
      expected: 1,
      failed_rules: values.map((value, index) => ({
        rule: `rule-${index}`,
        threshold: value,
        observed: value,
        denominator: 1,
        slice: "all",
        example_case_ids: [],
      })),
      example_case_ids: [],
    } as unknown as EvaluationDecision;

    const html = renderToStaticMarkup(<DecisionPanel decision={decision} detail={detail} />);

    for (const rendered of [
      "true",
      "false",
      "Not reported",
      "0",
      "1.25",
      "pass",
      "fail",
      "needs_review",
      "available",
      "Reported value withheld",
    ]) {
      expect(html).toContain(`<td>${rendered}</td>`);
    }
    expect(html).not.toContain("raw model output must stay hidden");
    expect(html).not.toContain("<td>Infinity</td>");
    expect(html).not.toContain("<td>NaN</td>");
  });
});
