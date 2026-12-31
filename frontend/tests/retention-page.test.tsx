import { renderToStaticMarkup } from "react-dom/server";
import { beforeEach, describe, expect, it, vi } from "vitest";

const mocks = vi.hoisted(() => ({
  getSession: vi.fn(),
  getRetentionTombstones: vi.fn(),
}));

vi.mock("server-only", () => ({}));
vi.mock("next/navigation", () => ({ usePathname: () => "/retention" }));
vi.mock("@/lib/api", () => ({ getRetentionTombstones: mocks.getRetentionTombstones }));
vi.mock("@/lib/session", () => ({ getSession: mocks.getSession }));
vi.mock("@/lib/retention-actions", () => ({ purgeRetentionAction: vi.fn() }));
vi.mock("@/lib/auth-actions", () => ({ logoutAction: vi.fn() }));
vi.mock("@/components/form-shared", () => ({
  initialActionState: { status: "idle" },
  useRefreshOnSuccess: vi.fn(),
}));

import RootLayout from "@/app/layout";
import RetentionLoading from "@/app/retention/loading";
import RetentionPage from "@/app/retention/page";
import { ApiError } from "@/lib/errors";
import type { SessionPayload } from "@/lib/session";

function session(roles: string[]): SessionPayload {
  return {
    apiKey: "api-key-must-not-render",
    identity: {
      tenant_id: "tenant-1",
      reviewer_id: "reviewer-1",
      roles,
    },
    expiresAt: Date.now() + 60_000,
  };
}

const tombstone = {
  resource_type: "fixture" as const,
  resource_id: `sha256:${"a".repeat(64)}`,
  reason: "reviewer_request" as const,
  actor: "reviewer-1",
  created_at: "2026-12-31T00:00:00+00:00",
  dependent_run_ids: ["run-1"],
};

describe("retention page", () => {
  beforeEach(() => {
    mocks.getSession.mockReset();
    mocks.getRetentionTombstones.mockReset();
    mocks.getRetentionTombstones.mockResolvedValue({ tombstones: [tombstone] });
  });

  it("shows tombstones and the validated purge form to reviewers without exposing the API key", async () => {
    mocks.getSession.mockResolvedValue(session(["reader", "reviewer"]));

    const html = renderToStaticMarkup(await RetentionPage());

    expect(html).toContain("reviewer_request");
    expect(html).toContain('name="reason"');
    expect(html).toContain('name="fixture_refs"');
    expect(html).toContain('name="trace_ids"');
    expect(html).toContain('<option value="privacy_incident"');
    expect(html).toContain("Purge retention evidence");
    expect(html).not.toContain("api-key-must-not-render");
    expect(html).not.toContain('name="tenant_id"');
    expect(html).not.toContain('name="reviewer_id"');
  });

  it("keeps tombstones readable but hides mutation controls from readers", async () => {
    mocks.getSession.mockResolvedValue(session(["reader"]));

    const html = renderToStaticMarkup(await RetentionPage());

    expect(html).toContain("reviewer_request");
    expect(html).toContain("Read-only retention access");
    expect(html).not.toContain("<form");
    expect(html).not.toContain('name="reason"');
  });

  it("distinguishes an empty result from a load error", async () => {
    mocks.getSession.mockResolvedValue(session(["admin"]));
    mocks.getRetentionTombstones.mockResolvedValue({ tombstones: [] });
    const emptyHtml = renderToStaticMarkup(await RetentionPage());
    expect(emptyHtml).toContain("No retention tombstones reported");
    expect(emptyHtml).not.toContain("Retention tombstones could not be loaded");

    mocks.getRetentionTombstones.mockRejectedValue(
      new ApiError(503, "unavailable", "Tombstone service unavailable", null),
    );
    const errorHtml = renderToStaticMarkup(await RetentionPage());
    expect(errorHtml).toContain("Retention tombstones could not be loaded");
    expect(errorHtml).toContain("Tombstone service unavailable");
    expect(errorHtml).not.toContain("No retention tombstones reported");
  });

  it("provides an honest loading status", () => {
    const html = renderToStaticMarkup(<RetentionLoading />);

    expect(html).toContain('role="status"');
    expect(html).toContain("Loading content-free retention tombstones…");
  });

  it("links retention from the primary navigation", async () => {
    mocks.getSession.mockResolvedValue(null);

    const html = renderToStaticMarkup(await RootLayout({ children: <div>Content</div> }));

    expect(html).toContain('aria-label="Primary navigation"');
    expect(html).toMatch(/<a(?=[^>]*aria-current="page")(?=[^>]*href="\/retention")[^>]*>Retention<\/a>/);
  });
});
