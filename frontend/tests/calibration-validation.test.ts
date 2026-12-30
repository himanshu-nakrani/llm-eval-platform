import { describe, expect, it } from "vitest";

import {
  CalibrationValidationError,
  calibrationRequestSchema,
  calibrationValidationMessage,
  parseCalibrationRequest,
} from "@/components/calibration-validation";

function makeExamples(count = 100): Record<string, unknown>[] {
  return Array.from({ length: count }, (_, index) => ({
    id: `example-${index}`,
    category: index % 2 === 0 ? "access" : "quality",
    expected: index % 2 === 0 ? "pass" : "fail",
    predicted: index % 3 === 0 ? "fail" : "pass",
  }));
}

function parseExamples(examples: unknown, rubricRevision = 1) {
  return parseCalibrationRequest(
    "grader-v1",
    rubricRevision,
    JSON.stringify(examples),
  );
}

describe("calibration request validation", () => {
  it("accepts exactly 100 strict examples and trims revision pins", () => {
    const result = parseCalibrationRequest(
      "  grader-v1  ",
      0,
      JSON.stringify(makeExamples()),
    );
    expect(result.grader_revision).toBe("grader-v1");
    expect(result.rubric_revision).toBe(0);
    expect(result.examples).toHaveLength(100);
  });

  it.each([99, 101])("rejects %i examples before an API request can be made", (count) => {
    const result = calibrationRequestSchema.safeParse({
      grader_revision: "grader-v1",
      rubric_revision: 1,
      examples: makeExamples(count),
    });
    expect(result.success).toBe(false);
    if (!result.success) {
      expect(calibrationValidationMessage(result.error)).toContain("exactly 100");
    }
  });

  it("rejects duplicate IDs after trimming", () => {
    const examples = makeExamples();
    examples[1]!.id = `  ${String(examples[0]!.id)}  `;
    const result = calibrationRequestSchema.safeParse({
      grader_revision: "grader-v1",
      rubric_revision: 1,
      examples,
    });
    expect(result.success).toBe(false);
    if (!result.success) {
      expect(calibrationValidationMessage(result.error)).toContain("duplicates an earlier example");
    }
  });

  it.each([
    ["extra fields", { extra: "not-allowed" }],
    ["invalid expected outcomes", { expected: "unknown" }],
    ["invalid predicted outcomes", { predicted: "unknown" }],
    ["blank categories", { category: "   " }],
  ])("rejects %s", (_label, override) => {
    const examples = makeExamples();
    examples[0] = { ...examples[0]!, ...override };
    expect(() => parseExamples(examples)).toThrow(CalibrationValidationError);
  });

  it.each([-1, 1.5, Number.NaN, Number.POSITIVE_INFINITY])(
    "rejects invalid rubric revision %s",
    (revision) => {
      expect(() => parseExamples(makeExamples(), revision)).toThrow(
        "Rubric revision must be a non-negative integer",
      );
    },
  );

  it("never echoes raw example values or keys in validation errors", () => {
    const examples = makeExamples() as unknown as Record<string, unknown>[];
    examples[0] = {
      id: "raw-secret-id",
      category: "raw-secret-category",
      expected: "raw-secret-expected",
      predicted: "raw-secret-predicted",
      rawSecretKey: "raw-secret-extra",
    };

    try {
      parseExamples(examples);
      throw new Error("Expected calibration validation to fail");
    } catch (error) {
      expect(error).toBeInstanceOf(CalibrationValidationError);
      const message = (error as Error).message;
      for (const secret of [
        "raw-secret-id",
        "raw-secret-category",
        "raw-secret-expected",
        "raw-secret-predicted",
        "rawSecretKey",
        "raw-secret-extra",
      ]) {
        expect(message).not.toContain(secret);
      }
    }
  });

  it("does not echo malformed JSON content", () => {
    expect(() =>
      parseCalibrationRequest(
        "grader-v1",
        1,
        '[{"id":"raw-secret-json"',
      ),
    ).toThrow(/valid JSON(?!.*raw-secret-json)/);
  });
});
