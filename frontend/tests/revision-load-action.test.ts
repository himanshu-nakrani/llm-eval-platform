import { beforeEach, describe, expect, it, vi } from "vitest";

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

import { loadDatasetRevisionAction } from "@/lib/actions";
import { ApiError } from "@/lib/errors";
import type { CaseRecord, DatasetDetail } from "@/lib/types";

function caseRecord(id: string, revision: number): CaseRecord {
  return {
    id,
    revision,
    category: "revision-test",
    input: { revision },
    expected: {},
    permitted_refs: [],
    redaction_state: "redacted",
    payload_approved: true,
    mandatory: false,
  };
}

function datasetWithCases(cases: CaseRecord[] | undefined): DatasetDetail {
  return {
    id: "dataset",
    name: "Dataset",
    current_revision: 2,
    selected_revision: 1,
    revisions: [
      { revision: 1, manifest_hash: "sha256:one" },
      { revision: 2, manifest_hash: "sha256:two" },
    ],
    cases,
  };
}

describe("server-backed historical revision loading", () => {
  beforeEach(() => {
    vi.clearAllMocks();
  });

  it("fetches disjoint r1 cases from the server while the editor starts on r2", async () => {
    mocks.getDataset.mockResolvedValue(datasetWithCases([caseRecord("historical-case", 1)]));

    const state = await loadDatasetRevisionAction("dataset", 1);

    expect(mocks.getDataset).toHaveBeenCalledWith("dataset", 1);
    expect(state).toMatchObject({
      status: "success",
      cases: [{ id: "historical-case", revision: 1 }],
    });
    expect(state.cases?.some((item) => item.id === "current-case")).toBe(false);
  });

  it("returns an error without cases when the historical fetch fails", async () => {
    mocks.getDataset.mockRejectedValue(
      new ApiError(503, "api_unavailable", "Historical revision is unavailable.", null),
    );

    const state = await loadDatasetRevisionAction("dataset", 1);

    expect(state).toEqual({ status: "error", message: "Historical revision is unavailable." });
    expect(state).not.toHaveProperty("cases");
  });

  it("treats absent historical case data as an error instead of an empty editor", async () => {
    mocks.getDataset.mockResolvedValue(datasetWithCases(undefined));

    const state = await loadDatasetRevisionAction("dataset", 1);

    expect(state.status).toBe("error");
    expect(state.message).toContain("No cases");
    expect(state).not.toHaveProperty("cases");
  });
});
