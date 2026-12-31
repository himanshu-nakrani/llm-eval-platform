import { beforeEach, describe, expect, it, vi } from "vitest";

const mocks = vi.hoisted(() => ({
  purgeRetention: vi.fn(),
  getSession: vi.fn(),
  revalidatePath: vi.fn(),
}));

vi.mock("next/cache", () => ({ revalidatePath: mocks.revalidatePath }));
vi.mock("@/lib/api", () => ({ purgeRetention: mocks.purgeRetention }));
vi.mock("@/lib/session", () => ({ getSession: mocks.getSession }));

import { ApiError } from "@/lib/errors";
import { purgeRetentionAction } from "@/lib/retention-actions";
import type { SessionPayload } from "@/lib/session";

function session(roles: string[]): SessionPayload {
  return {
    apiKey: "server-only-api-key",
    identity: {
      tenant_id: "tenant-from-session",
      reviewer_id: "reviewer-from-session",
      roles,
    },
    expiresAt: Date.now() + 60_000,
  };
}

function purgeForm(): FormData {
  const form = new FormData();
  form.set("reason", "reviewer_request");
  form.set("fixture_refs", `sha256:${"a".repeat(64)}`);
  form.set("trace_ids", "trace-1, trace:2");
  return form;
}

async function submit(form: FormData) {
  return purgeRetentionAction({ status: "idle" }, form);
}

describe("retention purge action", () => {
  beforeEach(() => {
    mocks.purgeRetention.mockReset();
    mocks.getSession.mockReset();
    mocks.revalidatePath.mockReset();
    mocks.getSession.mockResolvedValue(session(["reader", "reviewer"]));
    mocks.purgeRetention.mockResolvedValue({
      purged: [{ resource_type: "fixture", resource_id: `sha256:${"a".repeat(64)}` }],
      dependent_run_ids: ["run/1"],
    });
  });

  it("submits only validated purge fields and revalidates affected reports", async () => {
    const form = purgeForm();
    form.set("reason", "  reviewer_request  ");
    form.set("tenant_id", "client-tenant-must-be-ignored");
    form.set("reviewer_id", "client-reviewer-must-be-ignored");
    form.set("roles", "admin");

    const state = await submit(form);

    expect(state.status).toBe("success");
    expect(mocks.purgeRetention).toHaveBeenCalledWith({
      reason: "reviewer_request",
      fixture_refs: [`sha256:${"a".repeat(64)}`],
      trace_ids: ["trace-1", "trace:2"],
    });
    const request = mocks.purgeRetention.mock.calls[0]?.[0] as Record<string, unknown>;
    expect(request).not.toHaveProperty("tenant_id");
    expect(request).not.toHaveProperty("reviewer_id");
    expect(request).not.toHaveProperty("roles");
    expect(mocks.revalidatePath).toHaveBeenCalledWith("/retention");
    expect(mocks.revalidatePath).toHaveBeenCalledWith("/evaluations");
    expect(mocks.revalidatePath).toHaveBeenCalledWith("/evaluations/run%2F1");
    expect(state.message).toContain("Stored decisions remain immutable.");
  });

  it("accepts omitted optional reference lists as empty arrays", async () => {
    const form = new FormData();
    form.set("reason", "reviewer_request");
    mocks.purgeRetention.mockResolvedValue({ purged: [], dependent_run_ids: [] });

    const state = await submit(form);

    expect(state.status).toBe("success");
    expect(mocks.purgeRetention).toHaveBeenCalledWith({
      reason: "reviewer_request",
      fixture_refs: [],
      trace_ids: [],
    });
  });

  it("rejects an invalid reason code before calling the API", async () => {
    const form = purgeForm();
    form.set("reason", "   ");

    const state = await submit(form);

    expect(state).toMatchObject({ status: "error" });
    expect(state.message).toContain("reason");
    expect(mocks.purgeRetention).not.toHaveBeenCalled();
  });

  it("rejects malformed references without echoing sensitive input", async () => {
    const form = purgeForm();
    form.set("reason", "reviewer_request");
    form.set("fixture_refs", "sensitive-fixture-content-marker");

    const state = await submit(form);

    expect(state.status).toBe("error");
    expect(state.message).toContain("Fixture refs must be sha256:");
    expect(state.message).not.toContain("sensitive-fixture-content-marker");
    expect(mocks.purgeRetention).not.toHaveBeenCalled();
  });

  it("rejects free-text reasons without echoing them", async () => {
    const form = purgeForm();
    form.set("reason", "sensitive-reason-marker");

    const state = await submit(form);

    expect(state.status).toBe("error");
    expect(state.message).not.toContain("sensitive-reason-marker");
    expect(mocks.purgeRetention).not.toHaveBeenCalled();
  });

  it("denies readers using the server session rather than client-supplied roles", async () => {
    mocks.getSession.mockResolvedValue(session(["reader"]));
    const form = purgeForm();
    form.set("roles", "admin");

    const state = await submit(form);

    expect(state).toEqual({
      status: "error",
      message: "Retention purge requires a reviewer or admin role.",
    });
    expect(mocks.purgeRetention).not.toHaveBeenCalled();
  });

  it("preserves safe API errors and correlation IDs without logging inputs", async () => {
    const consoleSpy = vi.spyOn(console, "error").mockImplementation(() => {});
    mocks.purgeRetention.mockRejectedValue(
      new ApiError(422, "invalid_retention_request", "Retention request validation failed", "corr-1"),
    );

    const state = await submit(purgeForm());

    expect(state).toEqual({
      status: "error",
      message: "Retention request validation failed",
      correlationId: "corr-1",
    });
    expect(consoleSpy).not.toHaveBeenCalled();
    consoleSpy.mockRestore();
  });

  it("withholds unexpected error details and never logs sensitive input", async () => {
    const consoleSpy = vi.spyOn(console, "error").mockImplementation(() => {});
    mocks.purgeRetention.mockRejectedValue(new Error("sensitive-reason-marker"));

    const state = await submit(purgeForm());

    expect(state.status).toBe("error");
    expect(state.message).not.toContain("sensitive-reason-marker");
    expect(consoleSpy).not.toHaveBeenCalled();
    consoleSpy.mockRestore();
  });
});
