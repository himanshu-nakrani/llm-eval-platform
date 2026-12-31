import { renderToStaticMarkup } from "react-dom/server";
import { describe, expect, it, vi } from "vitest";

vi.mock("@/components/form-shared", () => ({
  initialActionState: { status: "idle" },
  useRefreshOnSuccess: vi.fn(),
}));
vi.mock("@/lib/actions", () => ({ createReviewAction: vi.fn() }));
vi.mock("@/lib/retention-actions", () => ({ purgeRetentionAction: vi.fn() }));

import { PurgeRetentionForm } from "@/components/purge-retention-form";
import { ReviewForm } from "@/components/review-form";

describe("form safety", () => {
  it("requires an explicit adjudication instead of defaulting to pass", () => {
    const html = renderToStaticMarkup(
      <ReviewForm runIds={["run-1"]} caseIdsByRun={{ "run-1": ["case-1"] }} />,
    );

    expect(html).toContain('aria-busy="false"');
    expect(html).toMatch(/<option(?=[^>]*selected="")(?=[^>]*value="")(?=[^>]*disabled="")[^>]*>Select a decision<\/option>/);
    expect(html).not.toMatch(/<option(?=[^>]*selected="")(?=[^>]*value="pass")[^>]*>/);
    expect(html).toContain("upheld or overridden");
  });

  it("uses a distinct danger action for irreversible retention purges", () => {
    const html = renderToStaticMarkup(<PurgeRetentionForm />);

    expect(html).toContain('aria-busy="false"');
    expect(html).toMatch(/<button class="button button-danger"[^>]*>Purge retention evidence<\/button>/);
  });
});
