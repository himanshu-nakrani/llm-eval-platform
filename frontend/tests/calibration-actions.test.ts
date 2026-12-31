import { beforeEach, describe, expect, it, vi } from "vitest";

const mocks = vi.hoisted(() => ({
  createDataset: vi.fn(),
  createDatasetRevision: vi.fn(),
  createEvaluation: vi.fn(),
  createFixture: vi.fn(),
  createReview: vi.fn(),
  getLatestCalibration: vi.fn(async (..._args: unknown[]) => ({ id: "calibration-1" })),
}));

vi.mock("server-only", () => ({}));
vi.mock("next/cache", () => ({ revalidatePath: vi.fn() }));
vi.mock("@/lib/api", () => mocks);

import { lookupLatestCalibrationAction } from "@/lib/actions";

function validForm(): FormData {
  const form = new FormData();
  form.set("grader_revision", " grader-v1 ");
  form.set("rubric_revision", "1");
  form.set("baseline_prompt_revision", " baseline-v1 ");
  form.set("candidate_prompt_revision", " candidate-v1 ");
  return form;
}

describe("historical calibration lookup action", () => {
  beforeEach(() => {
    vi.clearAllMocks();
  });

  it("looks up the latest read-only report with all four exact trimmed pins", async () => {
    const state = await lookupLatestCalibrationAction({ status: "idle" }, validForm());

    expect(state).toEqual({
      status: "success",
      message: "Latest calibration calibration-1 found for the exact grader, rubric, and prompt-pair pins.",
      href: "/calibrations/calibration-1",
    });
    expect(mocks.getLatestCalibration).toHaveBeenCalledWith(
      "grader-v1",
      1,
      "baseline-v1",
      "candidate-v1",
    );
  });

  it.each([
    ["grader_revision", "Grader revision"],
    ["baseline_prompt_revision", "Baseline prompt revision"],
    ["candidate_prompt_revision", "Candidate prompt revision"],
  ])("rejects a blank %s before calling the API", async (field, message) => {
    const form = validForm();
    form.set(field, "   ");

    const state = await lookupLatestCalibrationAction({ status: "idle" }, form);

    expect(state.status).toBe("error");
    expect(state.message).toContain(message);
    expect(mocks.getLatestCalibration).not.toHaveBeenCalled();
  });

  it("rejects an invalid rubric revision before calling the API", async () => {
    const form = validForm();
    form.set("rubric_revision", "-1");

    const state = await lookupLatestCalibrationAction({ status: "idle" }, form);

    expect(state.status).toBe("error");
    expect(state.message).toContain("Rubric revision must be a non-negative integer");
    expect(mocks.getLatestCalibration).not.toHaveBeenCalled();
  });

  it("does not echo raw pin values in validation errors", async () => {
    const form = validForm();
    const rawSecret = `raw-secret-${"x".repeat(128)}`;
    form.set("grader_revision", rawSecret);

    const state = await lookupLatestCalibrationAction({ status: "idle" }, form);

    expect(state.status).toBe("error");
    expect(state.message).not.toContain(rawSecret);
    expect(state.message).toContain("Raw pin values are not included");
    expect(mocks.getLatestCalibration).not.toHaveBeenCalled();
  });
});
