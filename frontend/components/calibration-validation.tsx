import { z, type ZodError } from "zod";

const requiredRevision = z
  .string()
  .min(1)
  .max(128)
  .refine((value) => value.trim().length > 0);
const rubricRevision = z.number().finite().int().nonnegative();

export const calibrationPinsSchema = z
  .object({
    grader_revision: requiredRevision,
    rubric_revision: rubricRevision,
    baseline_prompt_revision: requiredRevision,
    candidate_prompt_revision: requiredRevision,
  })
  .strict();

type CalibrationIssue = ZodError["issues"][number];

function safeIssueMessage(issue: CalibrationIssue): string {
  const [section] = issue.path;
  if (section === "grader_revision") {
    return "Grader revision must contain 1–128 characters.";
  }
  if (section === "rubric_revision") {
    return "Rubric revision must be a non-negative integer.";
  }
  if (section === "baseline_prompt_revision") {
    return "Baseline prompt revision must contain 1–128 characters.";
  }
  if (section === "candidate_prompt_revision") {
    return "Candidate prompt revision must contain 1–128 characters.";
  }
  return "The calibration lookup contains invalid or unexpected fields.";
}

export function calibrationValidationMessage(error: ZodError): string {
  const messages = error.issues.slice(0, 3).map(safeIssueMessage);
  if (messages.length === 0) {
    messages.push("The calibration lookup is invalid.");
  }
  if (error.issues.length > messages.length) {
    messages.push("Additional validation errors were omitted.");
  }
  return `${messages.join(" ")} Raw pin values are not included in validation errors.`;
}
