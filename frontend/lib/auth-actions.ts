"use server";

import { redirect } from "next/navigation";
import { z } from "zod";

import { verifyApiKey } from "@/lib/api";
import { clearSession, createSession } from "@/lib/session";
import { ApiError } from "@/lib/errors";
import type { ActionState } from "@/lib/types";

const loginInputSchema = z
  .object({ apiKey: z.string().min(1).max(4096) })
  .strict();
const correlationIdPattern = /^[A-Za-z0-9._-]{1,128}$/;
const loginErrorMessage = "Sign-in failed. Check your API key and try again.";

function loginError(error: unknown): ActionState {
  const candidate =
    error instanceof ApiError ? error.correlationId : null;
  const correlationId =
    candidate && correlationIdPattern.test(candidate) ? candidate : undefined;
  return {
    status: "error",
    message: loginErrorMessage,
    ...(correlationId ? { correlationId } : {}),
  };
}

export async function loginAction(
  _previousState: ActionState,
  formData: FormData,
): Promise<ActionState> {
  const input = loginInputSchema.safeParse({
    apiKey: formData.get("api_key"),
  });
  if (!input.success) {
    return { status: "error", message: loginErrorMessage };
  }

  try {
    const identity = await verifyApiKey(input.data.apiKey);
    await createSession(input.data.apiKey, identity);
  } catch (error) {
    return loginError(error);
  }

  redirect("/");
}

export async function logoutAction(): Promise<void> {
  await clearSession();
  redirect("/login");
}
