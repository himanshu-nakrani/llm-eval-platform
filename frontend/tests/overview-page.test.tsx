import { renderToStaticMarkup } from "react-dom/server";
import { beforeEach, describe, expect, it, vi } from "vitest";

const mocks = vi.hoisted(() => ({
  getEvaluations: vi.fn(),
  getDatasets: vi.fn(),
  getTraces: vi.fn(),
}));

vi.mock("@/lib/api", () => mocks);

import OverviewPage from "@/app/page";
import { ApiError } from "@/lib/errors";

const evaluations = [
  {
    run_id: "run-allowed",
    state: "complete" as const,
    decision: "allowed" as const,
    dataset: { id: "dataset-v1", revision: 1 },
    created_at: "2026-01-01T00:00:00Z",
  },
  {
    run_id: "run-blocked",
    state: "complete" as const,
    decision: "blocked" as const,
    dataset: { id: "dataset-v1", revision: 2 },
    created_at: "2026-01-01T00:01:00Z",
  },
];

describe("overview page integration", () => {
  beforeEach(() => {
    vi.clearAllMocks();
    mocks.getEvaluations.mockResolvedValue({ evaluations });
    mocks.getDatasets.mockResolvedValue({
      datasets: [{ id: "dataset-v1", name: "Dataset", current_revision: 2 }],
    });
    mocks.getTraces.mockResolvedValue({
      traces: [
        { trace_id: "trace-1", state: "complete", first_seen_at: "2026-01-01T00:00:00Z" },
        { trace_id: "trace-2", state: "partial", first_seen_at: "2026-01-01T00:01:00Z" },
      ],
    });
  });

  it("renders live outcomes, record summaries, and recent runs together", async () => {
    // Arrange / act
    const html = renderToStaticMarkup(await OverviewPage());

    // Assert
    expect(html).toContain("Evaluation outcomes");
    expect(html).toContain("run-allowed");
    expect(html).toContain("run-blocked");
    expect(html).toContain("Allowed");
    expect(html).toContain("Blocked");
    expect(html).toContain("Current workbench records");
  });

  it("keeps independent dataset and trace summaries when evaluations fail", async () => {
    // Arrange
    mocks.getEvaluations.mockRejectedValue(
      new ApiError(503, "unavailable", "Evaluation service is unavailable", "corr-503"),
    );

    // Act
    const html = renderToStaticMarkup(await OverviewPage());

    // Assert
    expect(html).toContain("Evaluations could not be loaded");
    expect(html).toContain("corr-503");
    expect(html).toContain("Unavailable");
    expect(html).toContain("Datasets");
    expect(html).toContain("Traces");
    expect(html).not.toContain("Datasets could not be loaded");
    expect(html).not.toContain("Traces could not be loaded");
    expect(html).not.toContain("Evaluation outcomes");
  });
});
