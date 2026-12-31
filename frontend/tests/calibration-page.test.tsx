import { renderToStaticMarkup } from "react-dom/server";
import { describe, expect, it, vi } from "vitest";

vi.mock("@/lib/actions", () => ({
  lookupLatestCalibrationAction: vi.fn(),
}));

import CalibrationsPage from "@/app/calibrations/page";

describe("calibration collection page", () => {
  it("explains that evidence-backed collection and automated nuance approval are disabled", () => {
    const html = renderToStaticMarkup(<CalibrationsPage />);

    expect(html).toContain("Evidence-backed calibration collection is not enabled");
    expect(html).toContain("Bare-label calibration creation was removed");
    expect(html).toContain("Automated nuance approval is disabled");
    expect(html).toContain("calibration_evidence_required");
  });

  it("removes the create action while retaining the exact four-pin historical lookup", () => {
    const html = renderToStaticMarkup(<CalibrationsPage />);

    expect(html).not.toContain("Create a pinned calibration");
    expect(html).not.toContain("Create calibration report");
    expect(html).not.toContain('id="calibration-examples"');
    expect(html.match(/<form/g)).toHaveLength(1);
    expect(html).toContain("Find the latest pinned report");
    expect(html).toContain('name="grader_revision"');
    expect(html).toContain('name="rubric_revision"');
    expect(html).toContain('name="baseline_prompt_revision"');
    expect(html).toContain('name="candidate_prompt_revision"');
  });
});
