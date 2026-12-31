"use server";

import { revalidatePath } from "next/cache";
import { z, type ZodError } from "zod";

import { purgeRetention } from "@/lib/api";
import { ApiError } from "@/lib/errors";
import { getSession } from "@/lib/session";
import type { ActionState, RetentionPurgeReasonCode } from "@/lib/types";

class RetentionInputError extends Error {}

const fixtureRefSchema = z.string().regex(
  /^sha256:[0-9a-f]{64}$/,
  "Fixture refs must be sha256: followed by exactly 64 lowercase hexadecimal characters.",
);
const traceIdSchema = z.string().regex(
  /^[A-Za-z0-9][A-Za-z0-9_.:-]{0,127}$/,
  "Trace IDs must be 1–128 route-safe characters.",
);
const purgeReasonCodes: Record<string, true> = {
  reviewer_request: true,
  privacy_incident: true,
  legal_erasure: true,
};
const retentionPurgeReasonSchema = z.string().refine(
  (value): value is RetentionPurgeReasonCode => purgeReasonCodes[value] === true,
  "Reason code is invalid.",
);

const retentionPurgeSchema = z
  .object({
    reason: retentionPurgeReasonSchema,
    fixture_refs: z
      .array(fixtureRefSchema)
      .max(100, "No more than 100 fixture refs may be submitted."),
    trace_ids: z
      .array(traceIdSchema)
      .max(100, "No more than 100 trace IDs may be submitted."),
  })
  .strict();

function readString(formData: FormData, key: string): string {
  const value = formData.get(key);
  return typeof value === "string" ? value.trim() : "";
}

function readList(formData: FormData, key: string): string[] {
  return readString(formData, key)
    .split(/[\n,]+/)
    .map((value) => value.trim())
    .filter(Boolean);
}

function validationMessage(error: ZodError): string {
  return error.issues
    .map((issue) => `${issue.path.join(".") || "Request"}: ${issue.message}`)
    .join(" ");
}

function retentionActionError(error: unknown): ActionState {
  if (error instanceof RetentionInputError) {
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
  return {
    status: "error",
    message: "The retention purge could not be completed. Verify the tombstones before retrying.",
  };
}

async function requirePurgeAccess(): Promise<void> {
  const session = await getSession();
  if (!session) {
    throw new RetentionInputError("Your workbench session is missing or expired. Sign in again.");
  }
  const allowed = session.identity.roles.some(
    (role) => role === "reviewer" || role === "admin",
  );
  if (!allowed) {
    throw new RetentionInputError("Retention purge requires a reviewer or admin role.");
  }
}

export async function purgeRetentionAction(
  _previousState: ActionState,
  formData: FormData,
): Promise<ActionState> {
  try {
    await requirePurgeAccess();
    const input = retentionPurgeSchema.parse({
      reason: readString(formData, "reason"),
      fixture_refs: readList(formData, "fixture_refs"),
      trace_ids: readList(formData, "trace_ids"),
    });
    const result = await purgeRetention(input);

    revalidatePath("/retention");
    revalidatePath("/evaluations");
    for (const runId of result.dependent_run_ids) {
      revalidatePath(`/evaluations/${encodeURIComponent(runId)}`);
    }

    return {
      status: "success",
      message: `Purge completed: ${result.purged.length} resources purged and ${result.dependent_run_ids.length} dependent runs reported non-replayable. Stored decisions remain immutable.`,
    };
  } catch (error) {
    // Purge inputs can be sensitive; unlike generic mutation logging, never log them here.
    return retentionActionError(error);
  }
}
