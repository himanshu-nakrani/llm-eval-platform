import { beforeEach, describe, expect, it, vi } from "vitest";

const mocks = vi.hoisted(() => ({
  createDataset: vi.fn(async (input: { id: string; name: string }) => ({
    id: input.id,
    name: input.name,
    current_revision: 0,
  })),
  createDatasetRevision: vi.fn(async () => ({
    revision: 3,
    manifest_hash: "sha256:revision",
  })),
  createEvaluation: vi.fn(),
  createFixture: vi.fn(async () => ({
    ref: `sha256:${"a".repeat(64)}`,
    redaction_state: "redacted",
    expires_at: "2026-01-01T00:00:00Z",
  })),
  createReview: vi.fn(),
  getLatestCalibration: vi.fn(),
  getDataset: vi.fn(),
}));

vi.mock("server-only", () => ({}));
vi.mock("next/cache", () => ({ revalidatePath: vi.fn() }));
vi.mock("@/lib/api", () => mocks);

import {
  createDatasetAction,
  createFixtureAction,
  createRevisionAction,
} from "@/lib/actions";

function fixtureForm(content: string): FormData {
  const form = new FormData();
  form.set("content", content);
  form.set("payload_approved", "true");
  form.set("redaction_state", "redacted");
  return form;
}

function revisionForm(expected: string, datasetId = "dataset-v1"): FormData {
  const form = new FormData();
  form.set("dataset_id", datasetId);
  form.set("case_count", "1");
  form.set("cases.0.id", "case-1");
  form.set("cases.0.category", "access");
  form.set("cases.0.input", "{}");
  form.set("cases.0.expected", expected);
  form.set("cases.0.permitted_refs", "");
  form.set("cases.0.redaction_state", "redacted");
  form.set("cases.0.payload_approved", "true");
  return form;
}

describe("JSON mutation number safety", () => {
  beforeEach(() => {
    vi.clearAllMocks();
  });

  it("rejects overflow and nested non-finite fixture values before the API", async () => {
    const state = await createFixtureAction(
      { status: "idle" },
      fixtureForm('{"outer":[{"overflow":1e400}]}'),
    );

    expect(state.status).toBe("error");
    expect(state.message).toContain("finite numbers");
    expect(mocks.createFixture).not.toHaveBeenCalled();
  });

  it("rejects nested overflow in case JSON before the API", async () => {
    const state = await createRevisionAction(
      { status: "idle" },
      revisionForm('{"nested":[1,{"overflow":1e400}]}'),
    );

    expect(state.status).toBe("error");
    expect(state.message).toContain("finite numbers");
    expect(mocks.createDatasetRevision).not.toHaveBeenCalled();
  });

  it("continues to accept deeply nested finite numbers", async () => {
    const state = await createFixtureAction(
      { status: "idle" },
      fixtureForm('{"outer":[{"finite":1e308}]}'),
    );

    expect(state.status).toBe("success");
    expect(mocks.createFixture).toHaveBeenCalledTimes(1);
  });
});

describe("dataset identifier validation", () => {
  beforeEach(() => {
    vi.clearAllMocks();
  });

  it.each([
    "../dataset",
    "dataset/other",
    "dataset\\other",
    ".",
    "..",
    "sk-live-rawSecret123",
    "api_key=raw-string-key",
  ])("rejects route-unsafe or credential-shaped dataset ID %s before the API", async (id) => {
    const form = new FormData();
    form.set("id", id);
    form.set("name", "Dataset");

    const state = await createDatasetAction({ status: "idle" }, form);

    expect(state.status).toBe("error");
    expect(state.message).toContain("Dataset ID");
    if (id.length > 2) {
      expect(state.message).not.toContain(id);
    }
    expect(mocks.createDataset).not.toHaveBeenCalled();
  });

  it.each(["model-v1", "sourceful-rag"])("accepts ordinary dataset ID %s", async (id) => {
    const form = new FormData();
    form.set("id", id);
    form.set("name", "Dataset");

    const state = await createDatasetAction({ status: "idle" }, form);

    expect(state.status).toBe("success");
    expect(mocks.createDataset).toHaveBeenCalledWith({ id, name: "Dataset" });
  });

  it("validates revision dataset IDs before the API", async () => {
    const state = await createRevisionAction(
      { status: "idle" },
      revisionForm("{}", "../dataset"),
    );

    expect(state.status).toBe("error");
    expect(state.message).toContain("Dataset ID");
    expect(mocks.createDatasetRevision).not.toHaveBeenCalled();
  });
});
