import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

const mocks = vi.hoisted(() => ({
  get: vi.fn<(name: string) => { name: string; value: string } | undefined>(),
  set: vi.fn<(options: Record<string, unknown>) => void>(),
}));

vi.mock("server-only", () => ({}));
vi.mock("next/headers", () => ({
  cookies: vi.fn(async () => ({ get: mocks.get, set: mocks.set })),
}));
vi.mock("node:crypto", async (importOriginal) => {
  const actual = await importOriginal<Record<string, unknown>>();
  return {
    ...actual,
    randomBytes: (size: number) => Uint8Array.from({ length: size }, (_, index) => index),
  };
});

import { SESSION_COOKIE } from "@/lib/auth-constants";
import {
  clearSession,
  createSession,
  decryptSession,
  encryptSession,
  getSession,
  SessionError,
  type SessionPayload,
} from "@/lib/session";

const SECRET = "0123456789abcdef0123456789abcdef";
const NOW = Date.UTC(2026, 0, 1);
const IV = Uint8Array.from({ length: 12 }, (_, index) => index);
const originalEnv = {
  AUTH_SESSION_SECRET: process.env.AUTH_SESSION_SECRET,
  AUTH_COOKIE_SECURE: process.env.AUTH_COOKIE_SECURE,
};

const identity = {
  tenant_id: "tenant-a",
  roles: ["reader", "reviewer"],
  reviewer_id: "reviewer-a",
};

function payload(): SessionPayload {
  return {
    apiKey: "reviewer-private-key",
    identity,
    expiresAt: NOW + 60_000,
  };
}

describe("workbench session cookie boundaries", () => {
  beforeEach(() => {
    mocks.get.mockReset();
    mocks.set.mockReset();
    vi.useFakeTimers();
    vi.setSystemTime(NOW);
    process.env.AUTH_SESSION_SECRET = SECRET;
    process.env.AUTH_COOKIE_SECURE = "true";
  });

  afterEach(() => {
    vi.useRealTimers();
    for (const [name, value] of Object.entries(originalEnv)) {
      if (value === undefined) {
        delete process.env[name];
      } else {
        process.env[name] = value;
      }
    }
  });

  it("creates an encrypted HTTP-only strict cookie with the configured lifetime", async () => {
    // Arrange / act
    await createSession("reviewer-private-key", identity);

    // Assert
    expect(mocks.set).toHaveBeenCalledTimes(1);
    const options = mocks.set.mock.calls[0]![0];
    expect(options.name).toBe(SESSION_COOKIE);
    expect(options).toMatchObject({
      httpOnly: true,
      sameSite: "strict",
      secure: true,
      path: "/",
      maxAge: 8 * 60 * 60,
    });
    const value = options.value as string;
    expect(value).not.toContain("reviewer-private-key");
    expect(decryptSession(value, SECRET, NOW)).toEqual({
      apiKey: "reviewer-private-key",
      identity,
      expiresAt: NOW + 8 * 60 * 60 * 1000,
    });
  });

  it("reads a valid unexpired session cookie", async () => {
    // Arrange
    const expected = payload();
    mocks.get.mockReturnValue({
      name: SESSION_COOKIE,
      value: encryptSession(expected, SECRET, IV),
    });

    // Act / assert
    await expect(getSession()).resolves.toEqual(expected);
  });

  it("returns null for a malformed cookie instead of throwing", async () => {
    // Arrange
    mocks.get.mockReturnValue({ name: SESSION_COOKIE, value: "not-a-valid-session" });

    // Act / assert
    await expect(getSession()).resolves.toBeNull();
  });

  it("returns null when the session secret is missing", async () => {
    // Arrange
    mocks.get.mockReturnValue({
      name: SESSION_COOKIE,
      value: encryptSession(payload(), SECRET, IV),
    });
    delete process.env.AUTH_SESSION_SECRET;

    // Act / assert
    await expect(getSession()).resolves.toBeNull();
  });

  it("rejects session creation without a secret before writing a cookie", async () => {
    // Arrange
    delete process.env.AUTH_SESSION_SECRET;

    // Act / assert
    await expect(createSession("reviewer-private-key", identity)).rejects.toBeInstanceOf(SessionError);
    expect(mocks.set).not.toHaveBeenCalled();
  });

  it("clears the cookie with an expired, empty, HTTP-only value", async () => {
    // Arrange / act
    await clearSession();

    // Assert
    const options = mocks.set.mock.calls[0]![0];
    expect(options.name).toBe(SESSION_COOKIE);
    expect(options).toMatchObject({
      value: "",
      httpOnly: true,
      sameSite: "strict",
      secure: true,
      path: "/",
      maxAge: 0,
      expires: new Date(0),
    });
  });
});
