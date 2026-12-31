import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

const mocks = vi.hoisted(() => ({ getSession: vi.fn() }));

vi.mock("server-only", () => ({}));
vi.mock("@/lib/session", () => ({ getSession: mocks.getSession }));

import { getRetentionTombstones, purgeRetention } from "@/lib/api";

const originalApiUrl = process.env.API_URL;

function jsonResponse(body: unknown): Response {
  return new Response(JSON.stringify(body), {
    status: 200,
    headers: { "Content-Type": "application/json" },
  });
}

describe("retention API", () => {
  beforeEach(() => {
    process.env.API_URL = "https://api.example.test";
    mocks.getSession.mockReset();
    mocks.getSession.mockResolvedValue({
      apiKey: "server-only-api-key",
      identity: {
        tenant_id: "tenant-1",
        reviewer_id: "reviewer-1",
        roles: ["reader", "reviewer"],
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

  it("projects tombstone responses onto content-free audit fields", async () => {
    const fetchMock = vi.fn(async (_input: RequestInfo | URL, _init?: RequestInit) => jsonResponse({
      tombstones: [{
        resource_type: "trace",
        resource_id: "trace-1",
        reason: "expired",
        actor: "system:retention-worker",
        created_at: "2026-12-31T00:00:00+00:00",
        dependent_run_ids: ["run-1"],
        payload: "trace-content-must-not-render",
        api_key: "api-key-must-not-render",
      }],
    }));
    vi.stubGlobal("fetch", fetchMock);

    const result = await getRetentionTombstones();

    expect(result).toEqual({
      tombstones: [{
        resource_type: "trace",
        resource_id: "trace-1",
        reason: "expired",
        actor: "system:retention-worker",
        created_at: "2026-12-31T00:00:00+00:00",
        dependent_run_ids: ["run-1"],
      }],
    });
    expect(JSON.stringify(result)).not.toContain("must-not-render");
    expect(fetchMock.mock.calls[0]?.[0]).toBe("https://api.example.test/v1/retention/tombstones");
  });

  it("posts purge references with a random idempotency key and the server session key", async () => {
    const fetchMock = vi.fn(async (_input: RequestInfo | URL, _init?: RequestInit) =>
      jsonResponse({ purged: [], dependent_run_ids: [] }),
    );
    vi.stubGlobal("fetch", fetchMock);
    const request = {
      reason: "reviewer_request" as const,
      fixture_refs: [`sha256:${"a".repeat(64)}`],
      trace_ids: ["trace-1"],
    };

    await purgeRetention(request);

    const [url, init] = fetchMock.mock.calls[0] ?? [];
    expect(url).toBe("https://api.example.test/v1/retention/purge");
    expect(init?.method).toBe("POST");
    const headers = new Headers(init?.headers);
    expect(headers.get("X-API-Key")).toBe("server-only-api-key");
    expect(headers.get("Idempotency-Key")).toMatch(
      /^[0-9a-f]{8}-[0-9a-f]{4}-[1-8][0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$/,
    );
    expect(JSON.parse(String(init?.body))).toEqual(request);
  });
});
