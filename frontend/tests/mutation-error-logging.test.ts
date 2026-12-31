import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import type { ActionState } from "@/lib/types";

const mocks = vi.hoisted(() => ({
  createDataset: vi.fn(),
  createDatasetRevision: vi.fn(),
  createEvaluation: vi.fn(),
  createFixture: vi.fn(),
  createReview: vi.fn(),
  getLatestCalibration: vi.fn(),
  getDataset: vi.fn(),
}));

vi.mock("server-only", () => ({}));
vi.mock("next/cache", () => ({ revalidatePath: vi.fn() }));
vi.mock("@/lib/api", () => mocks);

import {
  createDatasetAction,
  createEvaluationAction,
  createFixtureAction,
  createReviewAction,
  createRevisionAction,
} from "@/lib/actions";
import { ApiError } from "@/lib/errors";

interface MutationCase {
  marker: string;
  submit: () => Promise<ActionState>;
}

function datasetForm(): FormData {
  const form = new FormData();
  form.set("id", "dataset-v1");
  form.set("name", "Dataset");
  return form;
}

function fixtureForm(marker: string): FormData {
  const form = new FormData();
  form.set("content", JSON.stringify({ question: marker }));
  form.set("payload_approved", "true");
  form.set("redaction_state", "redacted");
  return form;
}

function revisionForm(marker: string): FormData {
  const form = new FormData();
  form.set("dataset_id", "dataset-v1");
  form.set("case_count", "1");
  form.set("cases.0.id", "case-1");
  form.set("cases.0.category", "access");
  form.set("cases.0.input", JSON.stringify({ question: marker }));
  form.set("cases.0.expected", "{}");
  form.set("cases.0.permitted_refs", "");
  form.set("cases.0.redaction_state", "redacted");
  form.set("cases.0.payload_approved", "true");
  return form;
}

function evaluationForm(): FormData {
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
    values[`${prefix}.adapter`] = JSON.stringify({ type: "fixture", ref: "fixture-ref" });
  }
  for (const [key, value] of Object.entries(values)) {
    form.set(key, value);
  }
  return form;
}

function reviewForm(marker: string): FormData {
  const form = new FormData();
  form.set("run_id", "run-1");
  form.set("case_id", "case-1");
  form.set("adjudicated_value", "fail");
  form.set("reason", marker);
  return form;
}

function mutationCases(): MutationCase[] {
  return [
    {
      marker: "raw-dataset-marker",
      submit: () => {
        mocks.createDataset.mockRejectedValue(new Error("raw-dataset-marker"));
        return createDatasetAction({ status: "idle" }, datasetForm());
      },
    },
    {
      marker: "raw-fixture-marker",
      submit: () => {
        mocks.createFixture.mockRejectedValue(new Error("raw-fixture-marker"));
        return createFixtureAction({ status: "idle" }, fixtureForm("raw-fixture-marker"));
      },
    },
    {
      marker: "raw-case-marker",
      submit: () => {
        mocks.createDatasetRevision.mockRejectedValue(new Error("raw-case-marker"));
        return createRevisionAction({ status: "idle" }, revisionForm("raw-case-marker"));
      },
    },
    {
      marker: "raw-evaluation-marker",
      submit: () => {
        mocks.createEvaluation.mockRejectedValue(new Error("raw-evaluation-marker"));
        return createEvaluationAction({ status: "idle" }, evaluationForm());
      },
    },
    {
      marker: "raw-review-marker",
      submit: () => {
        mocks.createReview.mockRejectedValue(new Error("raw-review-marker"));
        return createReviewAction({ status: "idle" }, reviewForm("raw-review-marker"));
      },
    },
  ];
}

describe("unexpected mutation error confidentiality", () => {
  beforeEach(() => {
    vi.clearAllMocks();
  });

  afterEach(() => {
    vi.restoreAllMocks();
  });

  it.fails.each(mutationCases())(
    "TESTGEN-LOG-001 does not log $marker from unexpected errors",
    async ({ marker, submit }) => {
      // Arrange
      const consoleSpy = vi.spyOn(console, "error").mockImplementation(() => {});

      // Act
      const state = await submit();

      // Assert
      expect(state).toEqual({
        status: "error",
        message: "The mutation could not be completed. Verify the record before retrying.",
      });
      expect(JSON.stringify(state)).not.toContain(marker);
      expect(consoleSpy).not.toHaveBeenCalled();
    },
  );

  it("preserves safe API errors and correlation IDs without logging", async () => {
    // Arrange
    const consoleSpy = vi.spyOn(console, "error").mockImplementation(() => {});
    mocks.createDataset.mockRejectedValue(
      new ApiError(409, "idempotency_conflict", "Request conflicts with an earlier submission", "corr-1"),
    );

    // Act
    const state = await createDatasetAction({ status: "idle" }, datasetForm());

    // Assert
    expect(state).toEqual({
      status: "error",
      message: "Request conflicts with an earlier submission",
      correlationId: "corr-1",
    });
    expect(consoleSpy).not.toHaveBeenCalled();
  });
});
