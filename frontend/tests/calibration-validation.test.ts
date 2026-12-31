import { describe, expect, it } from "vitest";

import {
  calibrationPinsSchema,
  calibrationValidationMessage,
} from "@/components/calibration-validation";

const validPins = {
  grader_revision: "grader-v1",
  rubric_revision: 1,
  baseline_prompt_revision: "baseline-v1",
  candidate_prompt_revision: "candidate-v1",
};

describe("historical calibration lookup pin validation", () => {
  it("preserves all four exact pins without trimming their identity", () => {
    const spacedPins = {
      grader_revision: "  grader-v1  ",
      rubric_revision: 0,
      baseline_prompt_revision: "  baseline-v1  ",
      candidate_prompt_revision: "  candidate-v1  ",
    };
    const result = calibrationPinsSchema.safeParse(spacedPins);

    expect(result.success).toBe(true);
    if (result.success) {
      expect(result.data).toEqual(spacedPins);
      expect(result.data.baseline_prompt_revision).not.toBe(validPins.baseline_prompt_revision);
    }
  });

  it.each([
    ["grader_revision", "Grader revision"],
    ["baseline_prompt_revision", "Baseline prompt revision"],
    ["candidate_prompt_revision", "Candidate prompt revision"],
  ])("rejects a blank %s with a safe field-specific error", (field, message) => {
    const result = calibrationPinsSchema.safeParse({ ...validPins, [field]: "   " });

    expect(result.success).toBe(false);
    if (!result.success) {
      expect(calibrationValidationMessage(result.error)).toContain(message);
    }
  });

  it.each([-1, 1.5, Number.NaN, Number.POSITIVE_INFINITY])(
    "rejects invalid rubric revision %s",
    (rubricRevision) => {
      const result = calibrationPinsSchema.safeParse({ ...validPins, rubric_revision: rubricRevision });

      expect(result.success).toBe(false);
      if (!result.success) {
        expect(calibrationValidationMessage(result.error)).toContain(
          "Rubric revision must be a non-negative integer",
        );
      }
    },
  );

  it("rejects unexpected create-request fields", () => {
    const result = calibrationPinsSchema.safeParse({
      ...validPins,
      examples: [],
    });

    expect(result.success).toBe(false);
  });

  it("never echoes raw pin values or unexpected keys in validation errors", () => {
    const rawSecret = `raw-secret-${"x".repeat(128)}`;
    const result = calibrationPinsSchema.safeParse({
      ...validPins,
      grader_revision: rawSecret,
      rawSecretKey: "raw-secret-extra",
    });

    expect(result.success).toBe(false);
    if (!result.success) {
      const message = calibrationValidationMessage(result.error);
      expect(message).not.toContain(rawSecret);
      expect(message).not.toContain("rawSecretKey");
      expect(message).not.toContain("raw-secret-extra");
      expect(message).toContain("Raw pin values are not included");
    }
  });
});
