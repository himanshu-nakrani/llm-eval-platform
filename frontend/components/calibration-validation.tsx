import { z, type ZodError } from "zod";

import type { CalibrationCreateRequest } from "@/lib/types";

export const CALIBRATION_SAMPLE_SIZE = 100;

const requiredRevision = z.string().trim().min(1).max(128);
const rubricRevision = z.number().finite().int().nonnegative();

export const calibrationPinsSchema = z
  .object({
    grader_revision: requiredRevision,
    rubric_revision: rubricRevision,
  })
  .strict();

const calibrationExampleSchema = z
  .object({
    id: requiredRevision,
    category: requiredRevision,
    expected: z.enum(["pass", "fail"]),
    predicted: z.enum(["pass", "fail"]),
  })
  .strict();

export const calibrationRequestSchema = calibrationPinsSchema
  .extend({
    examples: z.array(calibrationExampleSchema).length(CALIBRATION_SAMPLE_SIZE),
  })
  .strict()
  .superRefine((request, context) => {
    const firstSeen = new Map<string, number>();
    request.examples.forEach((example, index) => {
      const previousIndex = firstSeen.get(example.id);
      if (previousIndex !== undefined) {
        context.addIssue({
          code: z.ZodIssueCode.custom,
          path: ["examples", index, "id"],
          message: "Example IDs must be unique",
        });
      } else {
        firstSeen.set(example.id, index);
      }
    });
  });

export class CalibrationValidationError extends Error {
  constructor(message: string) {
    super(message);
    this.name = "CalibrationValidationError";
  }
}

type CalibrationIssue = ZodError["issues"][number];

function exampleFieldLabel(field: unknown): string | null {
  switch (field) {
    case "id":
      return "ID";
    case "category":
      return "category";
    case "expected":
      return "expected outcome";
    case "predicted":
      return "predicted outcome";
    default:
      return null;
  }
}

function safeIssueMessage(issue: CalibrationIssue): string {
  const [section, index, field] = issue.path;
  if (section === "examples") {
    if (typeof index !== "number") {
      return "Examples must be an array of exactly 100 valid objects.";
    }
    const label = exampleFieldLabel(field);
    if (issue.code === "custom" && field === "id") {
      return `Example ${index + 1} ID duplicates an earlier example.`;
    }
    return label
      ? `Example ${index + 1} ${label} is invalid.`
      : `Example ${index + 1} is invalid; check its fields.`;
  }
  if (section === "grader_revision") {
    return "Grader revision must contain 1–128 characters.";
  }
  if (section === "rubric_revision") {
    return "Rubric revision must be a non-negative integer.";
  }
  return "The calibration request contains invalid or unexpected fields.";
}

export function calibrationValidationMessage(error: ZodError): string {
  const messages = error.issues.slice(0, 3).map(safeIssueMessage);
  if (messages.length === 0) {
    messages.push("The calibration request is invalid.");
  }
  if (error.issues.length > messages.length) {
    messages.push("Additional validation errors were omitted.");
  }
  return `${messages.join(" ")} Raw example content is not included in validation errors.`;
}

export function parseCalibrationRequest(
  graderRevision: string,
  rubricRevision: number,
  examplesJson: string,
): CalibrationCreateRequest {
  let examples: unknown;
  try {
    examples = JSON.parse(examplesJson);
  } catch {
    throw new CalibrationValidationError(
      "Examples must be valid JSON. Raw example content is not included in validation errors.",
    );
  }

  const result = calibrationRequestSchema.safeParse({
    grader_revision: graderRevision,
    rubric_revision: rubricRevision,
    examples,
  });
  if (!result.success) {
    throw new CalibrationValidationError(calibrationValidationMessage(result.error));
  }
  return result.data;
}
