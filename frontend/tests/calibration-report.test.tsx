import { renderToStaticMarkup } from "react-dom/server";
import { describe, expect, it } from "vitest";

import {
  CalibrationReport,
  ConfusionMatrix,
  confusionMatrixRows,
} from "@/components/calibration-report";
import type { Calibration, CalibrationConfusionMatrix } from "@/lib/types";

const matrix: CalibrationConfusionMatrix = {
  expected_pass: { predicted_pass: 11, predicted_fail: 12 },
  expected_fail: { predicted_pass: 13, predicted_fail: 14 },
};

const calibration: Calibration = {
  id: "calibration-1",
  grader_revision: "grader-v1",
  rubric_revision: 1,
  baseline_prompt_revision: "baseline-v1",
  candidate_prompt_revision: "candidate-v1",
  sample_size: 100,
  held_out_agreement: 0.95,
  metrics: {
    overall_agreement: 0.9,
    calibration_agreement: 0.88,
    held_out_agreement: 0.95,
    overall_count: 100,
    calibration_count: 80,
    held_out_count: 20,
    confusion_matrix: matrix,
    per_category: {
      access: { agreement: 0.9, agreements: 45, count: 50 },
    },
    split_ids: { calibration: ["calibration-example"], held_out: ["held-out-example"] },
    automated_quality_approval: true,
  },
  automated_quality_approval: true,
  approval_reason: "calibration_evidence_required",
  created_by: "reviewer-1",
  created_at: null,
};

describe("historical automated quality approval", () => {
  it.each([
    ["high agreement and a stale API approval flag", calibration],
    [
      "low agreement and no API approval flag",
      {
        ...calibration,
        held_out_agreement: 0.2,
        automated_quality_approval: false,
        metrics: {
          ...calibration.metrics,
          held_out_agreement: 0.2,
          automated_quality_approval: false,
        },
      },
    ],
    [
      "missing legacy prompt pins",
      {
        ...calibration,
        baseline_prompt_revision: null,
        candidate_prompt_revision: null,
      },
    ],
  ])("always disables approval with the evidence reason for %s", (_label, historical) => {
    const html = renderToStaticMarkup(<CalibrationReport calibration={historical} />);

    expect(html).toContain('data-automated-quality="disabled"');
    expect(html).toContain('data-automated-quality-reason="calibration_evidence_required"');
    expect(html).toContain("Automated quality approval disabled");
    expect(html).toContain("calibration_evidence_required");
    expect(html).toContain("Historical reports are read-only");
    expect(html).not.toContain('data-automated-quality="enabled"');
    expect(html).not.toContain("Automated quality approval enabled");
  });
});

describe("calibration report identity and historical evidence", () => {
  it("shows both exact prompt revision pins", () => {
    const html = renderToStaticMarkup(<CalibrationReport calibration={calibration} />);

    expect(html).toContain("Baseline prompt revision");
    expect(html).toContain("baseline-v1");
    expect(html).toContain("Candidate prompt revision");
    expect(html).toContain("candidate-v1");
  });

  it("preserves spaced legacy pins as distinct exact identities", () => {
    const spaced: Calibration = {
      ...calibration,
      baseline_prompt_revision: " baseline-v1 ",
      candidate_prompt_revision: "  candidate-v1  ",
    };
    const html = renderToStaticMarkup(<CalibrationReport calibration={spaced} />);

    expect(html).toContain('<code class="legacy-pin"> baseline-v1 </code>');
    expect(html).toContain('<code class="legacy-pin">  candidate-v1  </code>');
    expect(html).not.toContain('<code class="legacy-pin">baseline-v1</code>');
    expect(html).not.toContain('<code class="legacy-pin">candidate-v1</code>');
  });

  it("keeps missing legacy pins visibly warning-labelled", () => {
    const legacy: Calibration = {
      ...calibration,
      baseline_prompt_revision: null,
      candidate_prompt_revision: null,
    };
    const html = renderToStaticMarkup(<CalibrationReport calibration={legacy} />);

    expect(html.match(/<dd class="text-warning">Missing \(legacy\)<\/dd>/g)).toHaveLength(2);
  });

  it("retains agreement, categories, and split membership as read-only evidence", () => {
    const html = renderToStaticMarkup(<CalibrationReport calibration={calibration} />);

    expect(html).toContain("Overall agreement");
    expect(html).toContain("90.00%");
    expect(html).toContain("Per-category agreement");
    expect(html).toContain("access");
    expect(html).toContain("Split membership");
    expect(html).toContain("calibration-example");
    expect(html).toContain("held-out-example");
    expect(html).not.toContain("<form");
    expect(html).not.toContain("Create calibration");
  });
});

describe("calibration confusion matrix", () => {
  it("keeps expected outcomes as rows and predicted outcomes as columns", () => {
    expect(confusionMatrixRows(matrix)).toEqual([
      { expected: "pass", predictedPass: 11, predictedFail: 12 },
      { expected: "fail", predictedPass: 13, predictedFail: 14 },
    ]);
  });

  it("renders every persisted count in the oriented matrix cells", () => {
    const html = renderToStaticMarkup(<ConfusionMatrix matrix={matrix} />);

    expect(html).toContain("Rows are expected outcomes; columns are grader predictions.");
    expect(html).toContain(
      '<tr data-expected="pass"><th scope="row">Expected pass</th><td>11</td><td>12</td></tr>',
    );
    expect(html).toContain(
      '<tr data-expected="fail"><th scope="row">Expected fail</th><td>13</td><td>14</td></tr>',
    );
  });
});
