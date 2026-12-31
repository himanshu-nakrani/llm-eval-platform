import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import type { SessionPayload } from "@/lib/session";

const mocks = vi.hoisted(() => ({
  getSession: vi.fn<() => Promise<SessionPayload | null>>(),
}));

vi.mock("server-only", () => ({}));
vi.mock("@/lib/session", () => ({ getSession: mocks.getSession }));

import { getLatestCalibration } from "@/lib/api";

const originalApiUrl = process.env.API_URL;
const pinIndexes = {
  grader_revision: 0,
  baseline_prompt_revision: 2,
  candidate_prompt_revision: 3,
} as const;

type PinField = keyof typeof pinIndexes;

describe("calibration API pin security", () => {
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

  it.fails.each([
    ["grader_revision", "sk-live-rawSecret123"],
    ["grader_revision", "api_key=raw-string-key"],
    ["baseline_prompt_revision", "person@example.com"],
    ["candidate_prompt_revision", "Bearer raw-string-token"],
  ] as Array<[PinField, string]>)(
    "TESTGEN-CALIB-001 rejects credential-shaped %s before fetch",
    async (field, marker) => {
      // Arrange
      const fetchMock = vi.fn(async (_input: RequestInfo | URL) => new Response("{}", { status: 200 }));
      vi.stubGlobal("fetch", fetchMock);
      const pins: [string, number, string, string] = [
        "grader-v1",
        3,
        "baseline-v1",
        "candidate-v1",
      ];
      pins[pinIndexes[field]] = marker;

      // Act / assert: the intended safe contract is rejection before any URL is fetched.
      await expect(getLatestCalibration(...pins)).rejects.toThrow();
      expect(fetchMock).not.toHaveBeenCalled();
    },
  );

  it("keeps ordinary operational words valid in exact pins", async () => {
    // Arrange
    const fetchMock = vi.fn(async (_input: RequestInfo | URL) =>
      new Response(JSON.stringify({ id: "calibration-1" }), { status: 200 }),
    );
    vi.stubGlobal("fetch", fetchMock);

    // Act
    await getLatestCalibration("api", 0, "customer_support", "raw");

    // Assert
    expect(fetchMock).toHaveBeenCalledTimes(1);
    const url = new URL(String(fetchMock.mock.calls[0]![0]));
    expect(Object.fromEntries(url.searchParams)).toEqual({
      grader_revision: "api",
      rubric_revision: "0",
      baseline_prompt_revision: "customer_support",
      candidate_prompt_revision: "raw",
    });
  });
});
