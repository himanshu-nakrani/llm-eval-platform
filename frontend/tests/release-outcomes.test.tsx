import { renderToStaticMarkup } from "react-dom/server";
import { describe, expect, it } from "vitest";

import { ReleaseOutcomes } from "@/components/release-outcomes";

describe("ReleaseOutcomes", () => {
  it("counts every returned decision and keeps missing decisions unknown", () => {
    const html = renderToStaticMarkup(
      <ReleaseOutcomes
        evaluations={[
          { run_id: "allowed-1", state: "complete", decision: "allowed" },
          { run_id: "allowed-2", state: "complete", decision: "allowed" },
          { run_id: "blocked-1", state: "complete", decision: "blocked" },
          { run_id: "review-1", state: "complete", decision: "needs_review" },
          { run_id: "pending-1", state: "running", decision: "pending" },
          { run_id: "missing-1", state: "running" },
        ]}
      />,
    );

    expect(html.match(/data-decision=/g)).toHaveLength(5);
    expect(html).toContain('data-decision="allowed"><dt>Allowed</dt><dd>2</dd>');
    expect(html).toContain('data-decision="blocked"><dt>Blocked</dt><dd>1</dd>');
    expect(html).toContain('data-decision="needs_review"><dt>Needs review</dt><dd>1</dd>');
    expect(html).toContain('data-decision="pending"><dt>Pending</dt><dd>1</dd>');
    expect(html).toContain('data-decision="unknown"><dt>Unknown decision</dt><dd>1</dd>');
  });

  it("does not infer a release outcome from an empty list", () => {
    const html = renderToStaticMarkup(<ReleaseOutcomes evaluations={[]} />);

    expect(html).toContain("Counts cover returned runs only");
    expect(html.match(/<dd>0<\/dd>/g)).toHaveLength(5);
  });
});
