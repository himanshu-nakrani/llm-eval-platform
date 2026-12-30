import { renderToStaticMarkup } from "react-dom/server";
import { describe, expect, it } from "vitest";

import {
  AutomatedQualityNotice,
  ConfusionMatrix,
  confusionMatrixRows,
  getAutomatedQualityState,
} from "@/components/calibration-report";
import type { CalibrationConfusionMatrix } from "@/lib/types";

const matrix: CalibrationConfusionMatrix = {
  expected_pass: { predicted_pass: 11, predicted_fail: 12 },
  expected_fail: { predicted_pass: 13, predicted_fail: 14 },
};

describe("automated quality approval semantics", () => {
  it("requires both the inclusive 85% threshold and the API boolean", () => {
    expect(getAutomatedQualityState(0.85, true)).toEqual({
      enabled: true,
      thresholdMet: true,
      apiEnabled: true,
    });
    expect(getAutomatedQualityState(0.849999, true).enabled).toBe(false);
    expect(getAutomatedQualityState(0.95, false).enabled).toBe(false);
    expect(getAutomatedQualityState(Number.NaN, true).enabled).toBe(false);
    expect(getAutomatedQualityState(undefined, true).enabled).toBe(false);
  });

  it("visibly disables approval below 85% even if the API flag is true", () => {
    const html = renderToStaticMarkup(
      <AutomatedQualityNotice heldOutAgreement={0.8} apiApproval={true} />,
    );
    expect(html).toContain('data-automated-quality="disabled"');
    expect(html).toContain("Automated quality approval disabled");
    expect(html).toContain("80.00%");
    expect(html).toContain("does not meet the 85% minimum");
    expect(html).toContain("nuance checks route to humans");
  });

  it("keeps approval disabled above the threshold when the API flag is false", () => {
    const html = renderToStaticMarkup(
      <AutomatedQualityNotice heldOutAgreement={0.95} apiApproval={false} />,
    );
    expect(html).toContain('data-automated-quality="disabled"');
    expect(html).toContain("API approval flag is not true");
  });

  it("renders the enabled state only when both inputs pass", () => {
    const html = renderToStaticMarkup(
      <AutomatedQualityNotice heldOutAgreement={0.85} apiApproval={true} />,
    );
    expect(html).toContain('data-automated-quality="enabled"');
    expect(html).toContain("Automated quality approval enabled");
    expect(html).toContain("85.00%");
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
