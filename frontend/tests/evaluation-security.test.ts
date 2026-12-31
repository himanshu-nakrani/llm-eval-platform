import { beforeEach, describe, expect, it, vi } from "vitest";

const mocks = vi.hoisted(() => ({
  createEvaluation: vi.fn(async (_request: unknown) => ({
    run_id: "run_test",
    state: "queued" as const,
    expected_cases: 1,
  })),
}));

vi.mock("server-only", () => ({}));
vi.mock("next/cache", () => ({ revalidatePath: vi.fn() }));
vi.mock("@/lib/api", () => ({
  createDataset: vi.fn(),
  createDatasetRevision: vi.fn(),
  createEvaluation: mocks.createEvaluation,
  createFixture: vi.fn(),
  createReview: vi.fn(),
  getLatestCalibration: vi.fn(),
  getDataset: vi.fn(),
}));

import { createEvaluationAction } from "@/lib/actions";
import { armSchema } from "@/lib/arm-validation";
import { containsSensitiveText } from "@/lib/privacy";
import type { EvaluationRequest } from "@/lib/types";

function validForm(): FormData {
  const form = new FormData();
  const values: Record<string, string> = {
    "dataset.id": "dataset-v1",
    "dataset.revision": "1",
    rubric_revision: "1",
    grader_revision: "grader-v1",
    "gate.policy_revision": "1",
    "gate.tolerance_points": "2",
    "gate.mandatory_categories": "access",
  };
  for (const prefix of ["baseline", "candidate"]) {
    values[`${prefix}.app_revision`] = "app-v1";
    values[`${prefix}.prompt_revision`] = "prompt-v1";
    values[`${prefix}.model`] = "model-v1";
    values[`${prefix}.provider_revision`] = "provider-v1";
    values[`${prefix}.tool_fixtures`] = "{}";
    values[`${prefix}.adapter`] = JSON.stringify({
      type: "fixture",
      ref: "fixture-ref",
    });
  }
  for (const [key, value] of Object.entries(values)) {
    form.set(key, value);
  }
  return form;
}

async function submit(form: FormData) {
  return createEvaluationAction({ status: "idle" }, form);
}

function submittedEvaluation(): EvaluationRequest {
  const request = mocks.createEvaluation.mock.calls[0]?.[0];
  if (!request) {
    throw new Error("Expected an evaluation request");
  }
  return request as EvaluationRequest;
}

const validArm = {
  app_revision: "app-v1",
  prompt_revision: "prompt-v1",
  model: "model-v1",
  provider_revision: "provider-v1",
  adapter: { type: "fixture", ref: `sha256:${"a".repeat(64)}` },
};

describe("sensitive text detection", () => {
  it.each([
    "api",
    "auth",
    "customer",
    "raw",
    "pii",
    "confidential",
    "get_customer",
    "rotate_api_key",
    "customer_support",
    "pii_leakage",
    "https://api.example.com/api/v1",
    "https://example.com/api",
  ])("does not reject ordinary text or URL shapes: %s", (value) => {
    expect(containsSensitiveText(value)).toBe(false);
  });

  it.each([
    "sk-live-rawSecret123",
    "case_sk-live-rawSecret123",
    "api_key=raw-string-key",
    "Bearer abc123",
    "eyJhbGciOiJIUzI1NiJ9.eyJzdWIiOiIxMjM0NTY3ODkwIn0.SflKxwRJSMeKKF2QT4fwpMeJf36POk6yJV_adQssw5c",
    "person@example.com",
    "https://user:pass@example.com/hook",
  ])("retains credential and email shape rejection: %s", (value) => {
    expect(containsSensitiveText(value)).toBe(true);
  });
});

describe("evaluation adapter security validation", () => {
  beforeEach(() => {
    mocks.createEvaluation.mockClear();
  });

  it.each([
    ["an empty map", {}],
    ["an exact sha256 reference", { search: `sha256:${"a".repeat(64)}` }],
    [
      "ordinary tool names",
      {
        get_customer: `sha256:${"a".repeat(64)}`,
        rotate_api_key: `sha256:${"b".repeat(64)}`,
      },
    ],
  ])("accepts %s for tool fixtures", async (_label, fixtures) => {
    const form = validForm();
    form.set("baseline.tool_fixtures", JSON.stringify(fixtures));
    const state = await submit(form);
    expect(state.status).toBe("success");
    expect(mocks.createEvaluation).toHaveBeenCalledTimes(1);
  });

  it.each([
    ["inline content", { search: "raw inline content" }],
    ["nested content", { search: { ref: `sha256:${"a".repeat(64)}` } }],
    ["a short digest", { search: `sha256:${"a".repeat(63)}` }],
    ["an uppercase digest", { search: `sha256:${"A".repeat(64)}` }],
    ["a digest without the prefix", { search: "a".repeat(64) }],
  ])("rejects %s before calling the API", async (_label, fixtures) => {
    const form = validForm();
    form.set("baseline.tool_fixtures", JSON.stringify(fixtures));
    const state = await submit(form);
    expect(state.status).toBe("error");
    expect(state.message).toContain("Tool fixture values");
    expect(mocks.createEvaluation).not.toHaveBeenCalled();
  });

  it.each([
    "https://user:raw-credential-value@example.com/hook",
    "https://user@example.com/hook",
    "https://:raw-credential-value@example.com/hook",
    "https://@example.com/hook",
  ])("rejects HTTP adapter credentials before calling the API: %s", async (url) => {
    const form = validForm();
    form.set("baseline.adapter", JSON.stringify({ type: "http", url }));
    const state = await submit(form);
    expect(state.status).toBe("error");
    expect(state.message).toContain("username or password credentials");
    expect(state.message).not.toContain("raw-credential-value");
    expect(mocks.createEvaluation).not.toHaveBeenCalled();
  });

  it.each([
    ["a query string", "https://example.com/hook?view=full", "must not include a query string"],
    ["a bare query delimiter", "https://example.com/hook?", "must not include a query string"],
    ["a fragment", "https://example.com/hook#details", "must not include a fragment"],
    ["a bare fragment delimiter", "https://example.com/hook#", "must not include a fragment"],
    ["a credential-shaped path", "https://example.com/sk-live-rawSecret123", "must not contain sensitive text"],
    ["an underscore-prefixed credential-shaped path", "https://example.com/case_sk-live-rawSecret123", "must not contain sensitive text"],
    ["a credential assignment in the path", "https://example.com/api_key=raw-string-key", "must not contain sensitive text"],
    ["an email address", "https://example.com/person@example.com", "must not contain sensitive text"],
    ["a missing hostname", "https:///hook", "must include a hostname"],
  ])("rejects an HTTP adapter URL with %s without echoing it", async (_label, url, message) => {
    const form = validForm();
    form.set("baseline.adapter", JSON.stringify({ type: "http", url }));
    const state = await submit(form);
    expect(state.status).toBe("error");
    expect(state.message).toContain(message);
    expect(state.message).not.toContain(url);
    expect(mocks.createEvaluation).not.toHaveBeenCalled();
  });

  it("retains non-http(s) scheme rejection", async () => {
    const form = validForm();
    form.set(
      "baseline.adapter",
      JSON.stringify({ type: "http", url: "ftp://example.com/hook" }),
    );
    const state = await submit(form);
    expect(state.status).toBe("error");
    expect(state.message).toContain("must use http or https");
    expect(mocks.createEvaluation).not.toHaveBeenCalled();
  });

  it.each([
    "https://example.com/hook",
    "http://localhost:8080/case_042/ask",
    "https://api.example.com/api/v1",
    "https://example.com/api",
  ])("accepts a safe HTTP adapter URL: %s", async (url) => {
    const form = validForm();
    form.set("baseline.adapter", JSON.stringify({ type: "http", url }));
    const state = await submit(form);
    expect(state.status).toBe("success");
    expect(mocks.createEvaluation).toHaveBeenCalledTimes(1);
  });
});

describe("arm pin security validation", () => {
  beforeEach(() => {
    mocks.createEvaluation.mockClear();
  });

  it.each(["app_revision", "prompt_revision", "model", "provider_revision"] as const)(
    "rejects a credential-shaped %s before calling the API without echoing it",
    async (field) => {
      const form = validForm();
      const credential = "sk-live-rawSecret123";
      form.set(`baseline.${field}`, credential);

      const state = await submit(form);

      expect(state.status).toBe("error");
      expect(state.message).toContain("Arm pin values");
      expect(state.message).not.toContain(credential);
      expect(mocks.createEvaluation).not.toHaveBeenCalled();
    },
  );

  it("rejects a route-unsafe evaluation dataset ID before calling the API", async () => {
    const form = validForm();
    form.set("dataset.id", "../dataset");

    const state = await submit(form);

    expect(state.status).toBe("error");
    expect(state.message).toContain("Dataset ID");
    expect(mocks.createEvaluation).not.toHaveBeenCalled();
  });

  it("rejects non-finite evaluation numbers before calling the API", async () => {
    const form = validForm();
    form.set("gate.tolerance_points", "1e400");

    const state = await submit(form);

    expect(state.status).toBe("error");
    expect(mocks.createEvaluation).not.toHaveBeenCalled();
  });

  it("keeps ordinary model and sourceful prompt pins valid", async () => {
    const form = validForm();
    form.set("baseline.model", "model-v1");
    form.set("baseline.prompt_revision", "sourceful-rag");

    const state = await submit(form);

    expect(state.status).toBe("success");
    expect(submittedEvaluation().baseline.model).toBe("model-v1");
    expect(submittedEvaluation().baseline.prompt_revision).toBe("sourceful-rag");
  });
});

describe("evaluation payload approval validation", () => {
  beforeEach(() => {
    mocks.createEvaluation.mockClear();
  });

  it("accepts explicit approval and submits it only for the opted-in arm", async () => {
    const approval = { approved: true, redaction_state: "redacted" };
    expect(
      armSchema.safeParse({ ...validArm, payload_approval: approval }).success,
    ).toBe(true);

    const form = validForm();
    form.set("baseline.payload_approval", "true");
    const state = await submit(form);

    expect(state.status).toBe("success");
    const request = submittedEvaluation();
    expect(request.baseline.payload_approval).toEqual(approval);
    expect(request.candidate).not.toHaveProperty("payload_approval");
  });

  it.each([
    ["false approval", { approved: false, redaction_state: "redacted" }],
    ["unredacted output", { approved: true, redaction_state: "unredacted" }],
    [
      "extra approval fields",
      { approved: true, redaction_state: "redacted", output: "raw customer payload" },
    ],
  ])("rejects %s", (_label, approval) => {
    expect(
      armSchema.safeParse({ ...validArm, payload_approval: approval }).success,
    ).toBe(false);
  });

  it("omits payload approval by default", async () => {
    const state = await submit(validForm());

    expect(state.status).toBe("success");
    const request = submittedEvaluation();
    expect(request.baseline).not.toHaveProperty("payload_approval");
    expect(request.candidate).not.toHaveProperty("payload_approval");
  });
});
