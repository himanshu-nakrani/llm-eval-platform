"use server";

import { revalidatePath } from "next/cache";
import { z, type ZodError } from "zod";

import {
  calibrationPinsSchema,
  calibrationValidationMessage,
} from "@/components/calibration-validation";
import {
  createDataset,
  createDatasetRevision,
  createEvaluation,
  createFixture,
  createReview,
  getDataset,
  getLatestCalibration,
} from "@/lib/api";
import { ApiError } from "@/lib/errors";
import { armSchema, datasetIdSchema } from "@/lib/arm-validation";
import { containsNonFiniteNumber } from "@/lib/json";
import type {
  ActionState,
  CaseInput,
  EvaluationRequest,
  RevisionLoadState,
} from "@/lib/types";

class ActionInputError extends Error {}

const jsonObjectSchema = z.record(z.unknown());
const requiredString = z.string().trim().min(1);
const positiveInteger = z.number().int().positive();
const caseSchema = z
  .object({
    id: requiredString,
    category: requiredString,
    input: jsonObjectSchema,
    expected: jsonObjectSchema,
    permitted_refs: z.array(requiredString),
    fixture_ref: requiredString.optional(),
    source_trace_id: requiredString.optional(),
    redaction_state: z.literal("redacted"),
    payload_approved: z.literal(true),
    mandatory: z.boolean(),
  })
  .strict();

const evaluationSchema = z
  .object({
    dataset: z
      .object({ id: datasetIdSchema, revision: positiveInteger })
      .strict(),
    baseline: armSchema,
    candidate: armSchema,
    rubric_revision: positiveInteger,
    grader_revision: requiredString,
    gate: z
      .object({
        policy_revision: positiveInteger,
        tolerance_points: z.number().finite().nonnegative(),
        mandatory_categories: z.array(requiredString),
      })
      .strict(),
  })
  .strict();

function readString(formData: FormData, key: string): string {
  const value = formData.get(key);
  return typeof value === "string" ? value.trim() : "";
}

function readRawString(formData: FormData, key: string): string {
  const value = formData.get(key);
  return typeof value === "string" ? value : "";
}

function readNumber(formData: FormData, key: string, label: string): number {
  const value = readString(formData, key);
  if (!value) {
    throw new ActionInputError(`${label} is required.`);
  }
  return Number(value);
}

function readList(formData: FormData, key: string): string[] {
  return readString(formData, key)
    .split(/[\n,]+/)
    .map((value) => value.trim())
    .filter(Boolean);
}

function readCheckbox(formData: FormData, key: string): boolean {
  return formData.get(key) === "true";
}

function parseJson(value: string, label: string): unknown {
  let parsed: unknown;
  try {
    parsed = JSON.parse(value);
  } catch {
    throw new ActionInputError(`${label} must be valid JSON.`);
  }
  if (containsNonFiniteNumber(parsed)) {
    throw new ActionInputError(`${label} must contain only finite numbers.`);
  }
  return parsed;
}

function parseJsonObject(value: string, label: string): Record<string, unknown> {
  const parsed = parseJson(value, label);
  if (!parsed || typeof parsed !== "object" || Array.isArray(parsed)) {
    throw new ActionInputError(`${label} must be a JSON object.`);
  }
  return parsed as Record<string, unknown>;
}

function validationMessage(error: ZodError): string {
  return error.issues
    .map((issue) => `${issue.path.join(".") || "Request"}: ${issue.message}`)
    .join(" ");
}

function mutationError(error: unknown): ActionState {
  if (error instanceof ActionInputError) {
    return { status: "error", message: error.message };
  }
  if (error instanceof z.ZodError) {
    return { status: "error", message: validationMessage(error) };
  }
  if (error instanceof ApiError) {
    return {
      status: "error",
      message: error.message,
      correlationId: error.correlationId ?? undefined,
    };
  }
  console.error("Workbench mutation failed", error);
  return {
    status: "error",
    message: "The mutation could not be completed. Verify the record before retrying.",
  };
}

function parseCases(formData: FormData): CaseInput[] {
  const count = readNumber(formData, "case_count", "Case count");
  if (!Number.isInteger(count) || count < 1 || count > 1000) {
    throw new ActionInputError("Case count must be an integer between 1 and 1,000.");
  }

  const cases = Array.from({ length: count }, (_, index) => {
    const prefix = `cases.${index}`;
    const fixtureRef = readString(formData, `${prefix}.fixture_ref`);
    const sourceTraceId = readString(formData, `${prefix}.source_trace_id`);
    return {
      id: readString(formData, `${prefix}.id`),
      category: readString(formData, `${prefix}.category`),
      input: parseJsonObject(readString(formData, `${prefix}.input`), `Case ${index + 1} input`),
      expected: parseJsonObject(
        readString(formData, `${prefix}.expected`),
        `Case ${index + 1} expected behavior`,
      ),
      permitted_refs: readList(formData, `${prefix}.permitted_refs`),
      fixture_ref: fixtureRef || undefined,
      source_trace_id: sourceTraceId || undefined,
      redaction_state: readString(formData, `${prefix}.redaction_state`),
      payload_approved: readCheckbox(formData, `${prefix}.payload_approved`),
      mandatory: readCheckbox(formData, `${prefix}.mandatory`),
    };
  });

  return z.array(caseSchema).min(1).parse(cases) as CaseInput[];
}

function parseArm(formData: FormData, prefix: "baseline" | "candidate") {
  const toolFixtures = readString(formData, `${prefix}.tool_fixtures`);
  const payloadApproval = readCheckbox(formData, `${prefix}.payload_approval`)
    ? { approved: true, redaction_state: "redacted" } as const
    : undefined;
  return {
    app_revision: readString(formData, `${prefix}.app_revision`),
    prompt_revision: readString(formData, `${prefix}.prompt_revision`),
    model: readString(formData, `${prefix}.model`),
    provider_revision: readString(formData, `${prefix}.provider_revision`),
    tool_fixtures: toolFixtures
      ? parseJsonObject(toolFixtures, `${prefix} tool fixtures`)
      : undefined,
    adapter: parseJson(readString(formData, `${prefix}.adapter`), `${prefix} adapter`),
    ...(payloadApproval ? { payload_approval: payloadApproval } : {}),
  };
}

function parseEvaluation(formData: FormData): EvaluationRequest {
  return evaluationSchema.parse({
    dataset: {
      id: readString(formData, "dataset.id"),
      revision: readNumber(formData, "dataset.revision", "Dataset revision"),
    },
    baseline: parseArm(formData, "baseline"),
    candidate: parseArm(formData, "candidate"),
    rubric_revision: readNumber(formData, "rubric_revision", "Rubric revision"),
    grader_revision: readString(formData, "grader_revision"),
    gate: {
      policy_revision: readNumber(formData, "gate.policy_revision", "Gate policy revision"),
      tolerance_points: readNumber(formData, "gate.tolerance_points", "Tolerance"),
      mandatory_categories: readList(formData, "gate.mandatory_categories"),
    },
  }) as EvaluationRequest;
}

export async function createDatasetAction(
  _previousState: ActionState,
  formData: FormData,
): Promise<ActionState> {
  try {
    const input = z
      .object({ id: datasetIdSchema, name: requiredString })
      .strict()
      .parse({ id: readString(formData, "id"), name: readString(formData, "name") });
    const dataset = await createDataset(input);
    revalidatePath("/datasets");
    revalidatePath("/evaluations");
    return {
      status: "success",
      message: `Dataset ${dataset.id} created at revision ${dataset.current_revision}.`,
      href: `/datasets/${encodeURIComponent(dataset.id)}`,
    };
  } catch (error) {
    return mutationError(error);
  }
}

export async function createRevisionAction(
  _previousState: ActionState,
  formData: FormData,
): Promise<ActionState> {
  try {
    const datasetId = datasetIdSchema.parse(readString(formData, "dataset_id"));
    const cases = parseCases(formData);
    const revision = await createDatasetRevision(datasetId, cases);
    revalidatePath("/datasets");
    revalidatePath(`/datasets/${datasetId}`);
    revalidatePath("/evaluations");
    return {
      status: "success",
      message: `Immutable revision ${revision.revision} created with manifest ${revision.manifest_hash}.`,
      href: `/datasets/${encodeURIComponent(datasetId)}?revision=${revision.revision}`,
    };
  } catch (error) {
    return mutationError(error);
  }
}

export async function loadDatasetRevisionAction(
  datasetId: string,
  revision: number,
): Promise<RevisionLoadState> {
  try {
    const id = datasetIdSchema.parse(datasetId);
    const selectedRevision = z.number().int().nonnegative().parse(revision);
    const dataset = await getDataset(id, selectedRevision);
    const selected = dataset.revisions.find((item) => item.revision === selectedRevision);
    if (!selected) {
      throw new ActionInputError(`Revision ${selectedRevision} was not returned by the API.`);
    }
    const reportedCases = dataset.cases ?? selected.cases;
    const cases = reportedCases?.filter((item) =>
      item.revision === undefined || item.revision === selectedRevision
    );
    if (!cases || cases.length === 0) {
      throw new ActionInputError(
        `No cases were returned for revision ${selectedRevision}; current drafts were not changed.`,
      );
    }
    return {
      status: "success",
      message: `Loaded ${cases.length} cases from revision ${selectedRevision} as an editable copy.`,
      cases,
      revision: selectedRevision,
    };
  } catch (error) {
    return mutationError(error);
  }
}

export async function createFixtureAction(
  _previousState: ActionState,
  formData: FormData,
): Promise<ActionState> {
  try {
    const input = z
      .object({
        content: jsonObjectSchema,
        payload_approved: z.literal(true),
        redaction_state: z.literal("redacted"),
      })
      .strict()
      .parse({
        content: parseJsonObject(readString(formData, "content"), "Fixture content"),
        payload_approved: readCheckbox(formData, "payload_approved"),
        redaction_state: readString(formData, "redaction_state"),
      });
    const fixture = await createFixture(input);
    return {
      status: "success",
      message: `Fixture ${fixture.ref} created. Expires ${fixture.expires_at}; copy the reference into a case.`,
    };
  } catch (error) {
    return mutationError(error);
  }
}

export async function createEvaluationAction(
  _previousState: ActionState,
  formData: FormData,
): Promise<ActionState> {
  try {
    const input = parseEvaluation(formData);
    const evaluation = await createEvaluation(input);
    revalidatePath("/evaluations");
    revalidatePath("/");
    return {
      status: "success",
      message: `Run ${evaluation.run_id} queued with ${evaluation.expected_cases} expected cases.`,
      href: `/evaluations/${encodeURIComponent(evaluation.run_id)}`,
    };
  } catch (error) {
    return mutationError(error);
  }
}

export async function createReviewAction(
  _previousState: ActionState,
  formData: FormData,
): Promise<ActionState> {
  try {
    const input = z
      .object({
        run_id: requiredString,
        case_id: requiredString,
        adjudicated_value: z.enum(["pass", "fail"]),
        reason: z.string().trim().min(1).max(5000),
      })
      .strict()
      .parse({
        run_id: readString(formData, "run_id"),
        case_id: readString(formData, "case_id"),
        adjudicated_value: readString(formData, "adjudicated_value"),
        reason: readString(formData, "reason"),
      });
    const review = await createReview(input.case_id, {
      run_id: input.run_id,
      adjudicated_value: input.adjudicated_value,
      reason: input.reason,
    });
    revalidatePath("/reviews");
    revalidatePath(`/evaluations/${input.run_id}`);
    return {
      status: "success",
      message: `Adjudication ${review.id} appended for ${review.case_id}. Automated scores are unchanged.`,
      href: `/evaluations/${encodeURIComponent(input.run_id)}`,
    };
  } catch (error) {
    return mutationError(error);
  }
}

export async function lookupLatestCalibrationAction(
  _previousState: ActionState,
  formData: FormData,
): Promise<ActionState> {
  try {
    const parsed = calibrationPinsSchema.safeParse({
      grader_revision: readRawString(formData, "grader_revision"),
      rubric_revision: readNumber(formData, "rubric_revision", "Rubric revision"),
      baseline_prompt_revision: readRawString(formData, "baseline_prompt_revision"),
      candidate_prompt_revision: readRawString(formData, "candidate_prompt_revision"),
    });
    if (!parsed.success) {
      throw new ActionInputError(calibrationValidationMessage(parsed.error));
    }
    const calibration = await getLatestCalibration(
      parsed.data.grader_revision,
      parsed.data.rubric_revision,
      parsed.data.baseline_prompt_revision,
      parsed.data.candidate_prompt_revision,
    );
    return {
      status: "success",
      message: `Latest calibration ${calibration.id} found for the exact grader, rubric, and prompt-pair pins.`,
      href: `/calibrations/${encodeURIComponent(calibration.id)}`,
    };
  } catch (error) {
    return mutationError(error);
  }
}
