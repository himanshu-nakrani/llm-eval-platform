import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import type { SessionPayload } from "@/lib/session";

const mocks = vi.hoisted(() => ({
  getSession: vi.fn<() => Promise<SessionPayload | null>>(),
}));

vi.mock("server-only", () => ({}));
vi.mock("@/lib/session", () => ({ getSession: mocks.getSession }));

import { getTraces, verifyApiKey } from "@/lib/api";

const originalEnv = {
  API_URL: process.env.API_URL,
  API_KEY: process.env.API_KEY,
};

function fetchReturning(body: unknown) {
  return vi.fn(async (_input: RequestInfo | URL, _init?: RequestInit) =>
    new Response(JSON.stringify(body), {
      status: 200,
      headers: { "Content-Type": "application/json" },
    }),
  );
}

describe("per-reviewer API authentication", () => {
  beforeEach(() => {
    mocks.getSession.mockReset();
    process.env.API_URL = "https://api.example.test";
    process.env.API_KEY = "shared-key-must-not-be-used";
  });

  afterEach(() => {
    vi.unstubAllGlobals();
    for (const [name, value] of Object.entries(originalEnv)) {
      if (value === undefined) {
        delete process.env[name];
      } else {
        process.env[name] = value;
      }
    }
  });

  it("fails with 401 before fetch when no valid session exists", async () => {
    mocks.getSession.mockResolvedValue(null);
    const fetchMock = fetchReturning({ traces: [] });
    vi.stubGlobal("fetch", fetchMock);

    await expect(getTraces()).rejects.toMatchObject({
      name: "ApiError",
      status: 401,
      code: "unauthorized",
    });
    expect(fetchMock).not.toHaveBeenCalled();
  });

  it("uses the decrypted per-user key instead of the shared environment key", async () => {
    mocks.getSession.mockResolvedValue({
      apiKey: "reviewer-a-private-key",
      identity: {
        tenant_id: "tenant-a",
        roles: ["reviewer"],
        reviewer_id: "reviewer_server_resolved",
      },
      expiresAt: Date.now() + 60_000,
    });
    const fetchMock = fetchReturning({ traces: [] });
    vi.stubGlobal("fetch", fetchMock);

    await getTraces();

    expect(fetchMock).toHaveBeenCalledTimes(1);
    const [url, init] = fetchMock.mock.calls[0]!;
    const headers = new Headers(init?.headers);
    expect(url).toBe("https://api.example.test/v1/traces");
    expect(headers.get("X-API-Key")).toBe("reviewer-a-private-key");
    expect(headers.get("X-API-Key")).not.toBe("shared-key-must-not-be-used");
  });

  it("validates a login key with one whoami call and no existing session", async () => {
    const identity = {
      tenant_id: "tenant-b",
      roles: ["reader", "reviewer"],
      reviewer_id: "reviewer_b",
    };
    const fetchMock = fetchReturning(identity);
    vi.stubGlobal("fetch", fetchMock);

    await expect(verifyApiKey("reviewer-b-login-key")).resolves.toEqual(identity);

    expect(mocks.getSession).not.toHaveBeenCalled();
    expect(fetchMock).toHaveBeenCalledTimes(1);
    const [url, init] = fetchMock.mock.calls[0]!;
    expect(url).toBe("https://api.example.test/v1/whoami");
    expect(new Headers(init?.headers).get("X-API-Key")).toBe(
      "reviewer-b-login-key",
    );
  });
});
