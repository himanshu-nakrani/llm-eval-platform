import { describe, expect, it, vi } from "vitest";

vi.mock("server-only", () => ({}));
vi.mock("next/headers", () => ({ cookies: vi.fn() }));

import {
  decryptSession,
  encryptSession,
  secureCookieEnabled,
  SessionError,
  type SessionPayload,
} from "@/lib/session";

const SECRET = "0123456789abcdef0123456789abcdef";
const WRONG_SECRET = "fedcba9876543210fedcba9876543210";
const NOW = Date.UTC(2026, 0, 1, 0, 0, 0);
const IV = Uint8Array.from([0, 1, 2, 3, 4, 5, 6, 7, 8, 9, 10, 11]);
const payload: SessionPayload = {
  apiKey: "reviewer-private-api-key",
  identity: {
    tenant_id: "tenant-a",
    roles: ["reader", "reviewer"],
    reviewer_id: "reviewer_server_resolved",
  },
  expiresAt: NOW + 60_000,
};
const validToken = encryptSession(payload, SECRET, IV);

describe("workbench session crypto", () => {
  it("round-trips the verified identity and per-user key", () => {
    expect(decryptSession(validToken, SECRET, NOW)).toEqual(payload);
  });

  it("rejects ciphertext tampering", () => {
    const raw = Buffer.from(validToken, "base64url");
    raw[raw.length - 1] ^= 1;

    expect(() =>
      decryptSession(raw.toString("base64url"), SECRET, NOW),
    ).toThrow(SessionError);
  });

  it("rejects a different session secret", () => {
    expect(() => decryptSession(validToken, WRONG_SECRET, NOW)).toThrow(
      SessionError,
    );
  });

  it("enforces expiry at the exact expiration instant", () => {
    const encoded = validToken;
    expect(decryptSession(encoded, SECRET, payload.expiresAt - 1)).toEqual(payload);
    expect(() =>
      decryptSession(encoded, SECRET, payload.expiresAt),
    ).toThrow(SessionError);
  });

  it("does not encode the raw API key as plaintext", () => {
    const encoded = validToken;
    const bytes = Buffer.from(encoded, "base64url");

    expect(encoded).toMatch(/^[A-Za-z0-9_-]+$/);
    expect(encoded).not.toContain(payload.apiKey);
    expect(bytes.includes(Buffer.from(payload.apiKey, "utf8"))).toBe(false);
    expect(bytes.toString("utf8")).not.toContain(payload.apiKey);
  });

  it("requires at least 32 bytes of session secret", () => {
    expect(() => encryptSession(payload, "too-short", IV)).toThrow(SessionError);
  });

  it("allows an explicit loopback HTTP cookie override", () => {
    expect(secureCookieEnabled({ NODE_ENV: "production" } as NodeJS.ProcessEnv)).toBe(true);
    expect(secureCookieEnabled({ NODE_ENV: "production", AUTH_COOKIE_SECURE: "false" } as NodeJS.ProcessEnv)).toBe(false);
    expect(secureCookieEnabled({ NODE_ENV: "development", AUTH_COOKIE_SECURE: "true" } as NodeJS.ProcessEnv)).toBe(true);
  });
});
