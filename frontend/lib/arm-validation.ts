import { z } from "zod";

const requiredString = z.string().trim().min(1);
const fixtureReferenceSchema = z.custom<`sha256:${string}`>(
  (value) =>
    typeof value === "string" && /^sha256:[0-9a-f]{64}$/.test(value),
  {
    message:
      "Tool fixture values must be sha256: references followed by exactly 64 lowercase hexadecimal characters; inline content is not allowed",
  },
);
const toolFixturesSchema = z.record(fixtureReferenceSchema);

const payloadApprovalSchema = z
  .object({
    approved: z.literal(true),
    redaction_state: z.literal("redacted"),
  })
  .strict();

const adapterSchema = z.discriminatedUnion("type", [
  z
    .object({ type: z.literal("fixture"), ref: requiredString })
    .strict(),
  z
    .object({
      type: z.literal("http"),
      url: requiredString
        .url()
        .refine((value) => /^https?:\/\//i.test(value), {
          message: "HTTP adapter URLs must use http or https",
        })
        .refine(
          (value) => {
            const url = new URL(value);
            return !url.username && !url.password;
          },
          {
            message: "HTTP adapter URLs must not include username or password credentials",
          },
        ),
    })
    .strict(),
]);

export const armSchema = z
  .object({
    app_revision: requiredString,
    prompt_revision: requiredString,
    model: requiredString,
    provider_revision: requiredString,
    tool_fixtures: toolFixturesSchema.optional(),
    adapter: adapterSchema,
    payload_approval: payloadApprovalSchema.optional(),
  })
  .strict();
