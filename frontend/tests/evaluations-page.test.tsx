import { renderToStaticMarkup } from "react-dom/server";
import { beforeEach, describe, expect, it, vi } from "vitest";

const mocks = vi.hoisted(() => ({
  getEvaluations: vi.fn(),
  getDatasets: vi.fn(),
}));

vi.mock("@/lib/api", () => mocks);
vi.mock("@/components/evaluation-form", () => ({ EvaluationForm: () => <div>Evaluation form</div> }));

import EvaluationsPage from "@/app/evaluations/page";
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

describe("evaluations page integration", () => {
  beforeEach(() => {
    vi.clearAllMocks();
    mocks.getEvaluations.mockResolvedValue({ evaluations });
    mocks.getDatasets.mockResolvedValue({ datasets: [] });
  });

  it("applies URL filters to the server-rendered run history", async () => {
    // Arrange / act
    const html = renderToStaticMarkup(
      await EvaluationsPage({
        searchParams: Promise.resolve({ decision: "blocked", state: "complete" }),
      }),
    );

    // Assert
    expect(html).toContain("Showing 1 of 2 runs");
    expect(html).toContain("run-blocked");
    expect(html).not.toContain("run-allowed");
    expect(html).toContain('action="/evaluations"');
    expect(html).toContain('method="get"');
  });

  it("does not render filters or infer outcomes when the run list fails", async () => {
    // Arrange
    mocks.getEvaluations.mockRejectedValue(
      new ApiError(503, "unavailable", "Evaluation service is unavailable", "corr-503"),
    );

    // Act
    const html = renderToStaticMarkup(
      await EvaluationsPage({ searchParams: Promise.resolve({ decision: "allowed" }) }),
    );

    // Assert
    expect(html).toContain("Evaluations could not be loaded");
    expect(html).toContain("corr-503");
    expect(html).not.toContain("Filter evaluation runs");
    expect(html).not.toContain("run-allowed");
    expect(html).not.toContain("run-blocked");
  });
});
