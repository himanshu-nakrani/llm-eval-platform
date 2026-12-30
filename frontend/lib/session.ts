import "server-only";

import {
  createCipheriv,
  createDecipheriv,
  createHash,
  randomBytes,
} from "node:crypto";

import { cookies } from "next/headers";
import { z } from "zod";

import {
  SESSION_COOKIE,
  SESSION_MAX_AGE_SECONDS,
} from "@/lib/auth-constants";
import {
  workbenchIdentitySchema,
  type WorkbenchIdentity,
} from "@/lib/identity";

const IV_BYTES = 12;
const AUTH_TAG_BYTES = 16;
const MIN_SECRET_BYTES = 32;

const sessionPayloadSchema = z
  .object({
    apiKey: z.string().min(1),
    identity: workbenchIdentitySchema,
    expiresAt: z.number().int().positive().max(Number.MAX_SAFE_INTEGER),
  })
  .strict();

export type SessionPayload = z.infer<typeof sessionPayloadSchema>;

export function secureCookieEnabled(
  env: NodeJS.ProcessEnv = process.env,
): boolean {
  if (env.AUTH_COOKIE_SECURE !== undefined) {
    return env.AUTH_COOKIE_SECURE === "true";
  }
  return env.NODE_ENV === "production";
}

export class SessionError extends Error {
  constructor() {
    super("The workbench session is invalid or expired.");
    this.name = "SessionError";
  }
}

function invalidSession(): never {
  throw new SessionError();
}

function sessionKey(secret: string): Buffer {
  if (Buffer.byteLength(secret, "utf8") < MIN_SECRET_BYTES) {
    invalidSession();
  }
  return createHash("sha256").update(secret, "utf8").digest();
}

/** Encrypt a session with an explicit IV so tests and callers are deterministic. */
export function encryptSession(
  payload: SessionPayload,
  secret: string,
  iv: Uint8Array,
): string {
  if (iv.byteLength !== IV_BYTES) {
    invalidSession();
  }

  const normalized = sessionPayloadSchema.parse(payload);
  const ivBuffer = Buffer.from(iv.buffer, iv.byteOffset, iv.byteLength);
  const cipher = createCipheriv("aes-256-gcm", sessionKey(secret), ivBuffer);
  const ciphertext = Buffer.concat([
    cipher.update(JSON.stringify(normalized), "utf8"),
    cipher.final(),
  ]);
  const tag = cipher.getAuthTag();

  return Buffer.concat([ivBuffer, tag, ciphertext]).toString("base64url");
}

/** Decrypt and strictly validate a session at the supplied epoch milliseconds. */
export function decryptSession(
  encoded: string,
  secret: string,
  now: number,
): SessionPayload {
  try {
    if (!/^[A-Za-z0-9_-]+$/.test(encoded) || !Number.isSafeInteger(now)) {
      invalidSession();
    }

    const raw = Buffer.from(encoded, "base64url");
    if (
      raw.toString("base64url") !== encoded ||
      raw.length <= IV_BYTES + AUTH_TAG_BYTES
    ) {
      invalidSession();
    }

    const iv = raw.subarray(0, IV_BYTES);
    const tag = raw.subarray(IV_BYTES, IV_BYTES + AUTH_TAG_BYTES);
    const ciphertext = raw.subarray(IV_BYTES + AUTH_TAG_BYTES);
    const decipher = createDecipheriv("aes-256-gcm", sessionKey(secret), iv);
    decipher.setAuthTag(tag);
    const plaintext = Buffer.concat([
      decipher.update(ciphertext),
      decipher.final(),
    ]).toString("utf8");
    const payload = sessionPayloadSchema.parse(JSON.parse(plaintext));

    if (payload.expiresAt <= now) {
      invalidSession();
    }
    return payload;
  } catch {
    throw new SessionError();
  }
}

export async function getSession(): Promise<SessionPayload | null> {
  const cookieStore = await cookies();
  const encoded = cookieStore.get(SESSION_COOKIE)?.value;
  const secret = process.env.AUTH_SESSION_SECRET;
  if (!encoded || !secret) {
    return null;
  }

  try {
    return decryptSession(encoded, secret, Date.now());
  } catch {
    return null;
  }
}

export async function createSession(
  apiKey: string,
  identity: WorkbenchIdentity,
): Promise<void> {
  const secret = process.env.AUTH_SESSION_SECRET;
  if (!secret) {
    invalidSession();
  }

  const encoded = encryptSession(
    {
      apiKey,
      identity,
      expiresAt: Date.now() + SESSION_MAX_AGE_SECONDS * 1000,
    },
    secret,
    randomBytes(IV_BYTES),
  );
  const cookieStore = await cookies();
  cookieStore.set({
    name: SESSION_COOKIE,
    value: encoded,
    httpOnly: true,
    sameSite: "strict",
    secure: secureCookieEnabled(),
    path: "/",
    maxAge: SESSION_MAX_AGE_SECONDS,
  });
}

export async function clearSession(): Promise<void> {
  const cookieStore = await cookies();
  cookieStore.set({
    name: SESSION_COOKIE,
    value: "",
    httpOnly: true,
    sameSite: "strict",
    secure: secureCookieEnabled(),
    path: "/",
    maxAge: 0,
    expires: new Date(0),
  });
}
