import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import type { WorkbenchIdentity } from "@/lib/identity";

const mocks = vi.hoisted(() => ({
  verifyApiKey: vi.fn<(apiKey: string) => Promise<WorkbenchIdentity>>(),
  createSession: vi.fn<
    (apiKey: string, identity: WorkbenchIdentity) => Promise<void>
  >(),
  clearSession: vi.fn<() => Promise<void>>(),
  redirect: vi.fn<(url: string) => never>(),
}));

vi.mock("server-only", () => ({}));
vi.mock("next/navigation", () => ({ redirect: mocks.redirect }));
vi.mock("@/lib/api", () => ({ verifyApiKey: mocks.verifyApiKey }));
vi.mock("@/lib/session", () => ({
  createSession: mocks.createSession,
  clearSession: mocks.clearSession,
}));

import { loginAction, logoutAction } from "@/lib/auth-actions";
import { ApiError } from "@/lib/errors";

const identity = {
  tenant_id: "tenant-a",
  roles: ["reader", "reviewer"],
  reviewer_id: "reviewer_server_resolved",
};

function loginForm(apiKey?: string): FormData {
  const form = new FormData();
  if (apiKey !== undefined) {
    form.set("api_key", apiKey);
  }
  return form;
}

describe("authentication server actions", () => {
  beforeEach(() => {
    mocks.verifyApiKey.mockReset();
    mocks.createSession.mockReset().mockResolvedValue(undefined);
    mocks.clearSession.mockReset().mockResolvedValue(undefined);
    mocks.redirect.mockReset().mockImplementation((_url: string): never => {
      throw new Error("NEXT_REDIRECT");
    });
  });

  afterEach(() => {
    vi.restoreAllMocks();
  });

  it("returns only a generic correlation-safe error for an invalid key", async () => {
    const apiKey = "invalid-private-key";
    mocks.verifyApiKey.mockRejectedValue(
      new ApiError(
        401,
        "unauthorized",
        `Backend rejected ${apiKey}`,
        "correlation-safe-123",
      ),
    );
    const consoleError = vi.spyOn(console, "error").mockImplementation(() => {});

    const state = await loginAction({ status: "idle" }, loginForm(apiKey));

    expect(state).toEqual({
      status: "error",
      message: "Sign-in failed. Check your API key and try again.",
      correlationId: "correlation-safe-123",
    });
    expect(JSON.stringify(state)).not.toContain(apiKey);
    expect(mocks.verifyApiKey).toHaveBeenCalledTimes(1);
    expect(mocks.verifyApiKey).toHaveBeenCalledWith(apiKey);
    expect(mocks.createSession).not.toHaveBeenCalled();
    expect(mocks.redirect).not.toHaveBeenCalled();
    expect(consoleError).not.toHaveBeenCalled();
  });

  it("does not call whoami or reflect a missing key", async () => {
    const state = await loginAction({ status: "idle" }, loginForm());

    expect(state).toEqual({
      status: "error",
      message: "Sign-in failed. Check your API key and try again.",
    });
    expect(mocks.verifyApiKey).not.toHaveBeenCalled();
    expect(mocks.createSession).not.toHaveBeenCalled();
  });

  it("creates a session from the verified identity before redirecting", async () => {
    mocks.verifyApiKey.mockResolvedValue(identity);

    await expect(
      loginAction({ status: "idle" }, loginForm("reviewer-a-private-key")),
    ).rejects.toThrow("NEXT_REDIRECT");

    expect(mocks.verifyApiKey).toHaveBeenCalledTimes(1);
    expect(mocks.createSession).toHaveBeenCalledWith(
      "reviewer-a-private-key",
      identity,
    );
    expect(mocks.redirect).toHaveBeenCalledWith("/");
  });

  it("clears the session on logout", async () => {
    await expect(logoutAction()).rejects.toThrow("NEXT_REDIRECT");

    expect(mocks.clearSession).toHaveBeenCalledTimes(1);
    expect(mocks.redirect).toHaveBeenCalledWith("/login");
  });
});
