import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import type { SessionPayload } from "@/lib/session";

const mocks = vi.hoisted(() => ({
  getSession: vi.fn<() => Promise<SessionPayload | null>>(),
}));

vi.mock("server-only", () => ({}));
vi.mock("@/lib/session", () => ({ getSession: mocks.getSession }));

import { getLatestCalibration } from "@/lib/api";

const originalApiUrl = process.env.API_URL;

describe("calibration API queries", () => {
  beforeEach(() => {
    process.env.API_URL = "https://api.example.test";
    mocks.getSession.mockResolvedValue({
      apiKey: "reviewer-private-key",
      identity: {
        tenant_id: "tenant-a",
        roles: ["reviewer"],
        reviewer_id: "reviewer-a",
      },
      expiresAt: Date.now() + 60_000,
    });
  });

  afterEach(() => {
    vi.unstubAllGlobals();
    if (originalApiUrl === undefined) {
      delete process.env.API_URL;
    } else {
      process.env.API_URL = originalApiUrl;
    }
  });

  it("includes all four exact pins in the latest-calibration query", async () => {
    const fetchMock = vi.fn(async (_input: RequestInfo | URL, _init?: RequestInit) =>
      new Response(JSON.stringify({}), {
        status: 200,
        headers: { "Content-Type": "application/json" },
      }),
    );
    vi.stubGlobal("fetch", fetchMock);

    await getLatestCalibration("grader v1", 7, "baseline/1", "candidate + 2");

    expect(fetchMock).toHaveBeenCalledTimes(1);
    const url = new URL(String(fetchMock.mock.calls[0]![0]));
    expect(url.pathname).toBe("/v1/calibrations");
    expect(Object.fromEntries(url.searchParams)).toEqual({
      grader_revision: "grader v1",
      rubric_revision: "7",
      baseline_prompt_revision: "baseline/1",
      candidate_prompt_revision: "candidate + 2",
    });
  });
});
