import { z } from "zod";

import { containsSensitiveText, validateHttpAdapterUrl } from "@/lib/privacy";

const requiredString = z.string().trim().min(1);
const armPinStringSchema = requiredString.superRefine((value, context) => {
  if (containsSensitiveText(value)) {
    context.addIssue({
      code: z.ZodIssueCode.custom,
      message: "Arm pin values must not contain credentials or sensitive text.",
    });
  }
});

export const datasetIdSchema = requiredString.max(128).superRefine((value, context) => {
  if (
    !/^[A-Za-z0-9_.:-]+$/.test(value) ||
    value === "." ||
    value === ".." ||
    containsSensitiveText(value)
  ) {
    context.addIssue({
      code: z.ZodIssueCode.custom,
      message: "Dataset ID must be a route-safe identifier without credentials or sensitive text.",
    });
  }
});
const fixtureReferenceSchema = z.custom<`sha256:${string}`>(
  (value) =>
    typeof value === "string" && /^sha256:[0-9a-f]{64}$/.test(value),
  {
    message:
      "Tool fixture values must be sha256: references followed by exactly 64 lowercase hexadecimal characters; inline content is not allowed",
  },
);
const toolFixturesSchema = z.record(fixtureReferenceSchema);

const httpAdapterUrlSchema = requiredString.superRefine((value, context) => {
  const result = validateHttpAdapterUrl(value);
  if (!result.success) {
    context.addIssue({ code: z.ZodIssueCode.custom, message: result.message });
  }
});

const payloadApprovalSchema = z
  .object({
    approved: z.literal(true),
    redaction_state: z.literal("redacted"),
  })
  .strict();

const adapterSchema = z.discriminatedUnion("type", [
  z
    .object({ type: z.literal("fixture"), ref: armPinStringSchema })
    .strict(),
  z
    .object({
      type: z.literal("http"),
      url: httpAdapterUrlSchema,
    })
    .strict(),
]);

export const armSchema = z
  .object({
    app_revision: armPinStringSchema,
    prompt_revision: armPinStringSchema,
    model: armPinStringSchema,
    provider_revision: armPinStringSchema,
    tool_fixtures: toolFixturesSchema.optional(),
    adapter: adapterSchema,
    payload_approval: payloadApprovalSchema.optional(),
  })
  .strict();
