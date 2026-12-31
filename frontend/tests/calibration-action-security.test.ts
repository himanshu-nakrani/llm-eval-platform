import { beforeEach, describe, expect, it, vi } from "vitest";

const mocks = vi.hoisted(() => ({
  createDataset: vi.fn(),
  createDatasetRevision: vi.fn(),
  createEvaluation: vi.fn(),
  createFixture: vi.fn(),
  createReview: vi.fn(),
  getLatestCalibration: vi.fn(async () => ({ id: "calibration-1" })),
  getDataset: vi.fn(),
}));

vi.mock("server-only", () => ({}));
vi.mock("next/cache", () => ({ revalidatePath: vi.fn() }));
vi.mock("@/lib/api", () => mocks);

import { lookupLatestCalibrationAction } from "@/lib/actions";

function validForm(): FormData {
  const form = new FormData();
  form.set("grader_revision", "grader-v1");
  form.set("rubric_revision", "3");
  form.set("baseline_prompt_revision", "baseline-v1");
  form.set("candidate_prompt_revision", "candidate-v1");
  return form;
}

describe("calibration action pin security", () => {
  beforeEach(() => {
    vi.clearAllMocks();
  });

  it.fails.each([
    "grader_revision",
    "baseline_prompt_revision",
    "candidate_prompt_revision",
  ])("TESTGEN-CALIB-001 rejects a credential-shaped %s before the API", async (field) => {
    // Arrange
    const marker = "sk-live-rawSecret123";
    const form = validForm();
    form.set(field, marker);

    // Act
    const state = await lookupLatestCalibrationAction({ status: "idle" }, form);

    // Assert
    expect(state.status).toBe("error");
    expect(state.message).not.toContain(marker);
    expect(mocks.getLatestCalibration).not.toHaveBeenCalled();
  });

  it("accepts ordinary operational words without a denylist", async () => {
    // Arrange
    const form = validForm();
    form.set("grader_revision", "api");
    form.set("baseline_prompt_revision", "customer_support");
    form.set("candidate_prompt_revision", "raw");

    // Act
    const state = await lookupLatestCalibrationAction({ status: "idle" }, form);

    // Assert
    expect(state.status).toBe("success");
    expect(mocks.getLatestCalibration).toHaveBeenCalledWith(
      "api",
      3,
      "customer_support",
      "raw",
    );
  });
});
