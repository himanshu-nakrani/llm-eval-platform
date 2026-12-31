import { renderToStaticMarkup } from "react-dom/server";
import { describe, expect, it } from "vitest";

import { DecisionBadge } from "@/components/decision-badge";
import { EvaluationTable } from "@/components/evaluation-table";
import { isAllowed } from "@/lib/decision";

describe("DecisionBadge", () => {
  it("marks allowed as the only positive decision", () => {
    const html = renderToStaticMarkup(<DecisionBadge value="allowed" />);
    expect(html).toContain('data-decision="allowed"');
    expect(html).toContain("decision-positive");
    expect(html).toContain("Allowed");
    expect(isAllowed("allowed")).toBe(true);
  });

  it("marks blocked as critical", () => {
    const html = renderToStaticMarkup(<DecisionBadge value="blocked" />);
    expect(html).toContain('data-decision="blocked"');
    expect(html).toContain("decision-critical");
    expect(html).toContain("Blocked");
    expect(isAllowed("blocked")).toBe(false);
  });

  it("marks needs_review as warning and explicitly not a pass", () => {
    const html = renderToStaticMarkup(<DecisionBadge value="needs_review" />);
    expect(html).toContain('data-decision="needs_review"');
    expect(html).toContain("decision-warning");
    expect(html).toContain("Needs review");
    expect(html).toContain("decision-description");
    expect(html).toContain("this is not a pass");
    expect(isAllowed("needs_review")).toBe(false);
  });

  it("never presents pending evidence as allowed", () => {
    const html = renderToStaticMarkup(<DecisionBadge value="pending" />);
    expect(html).toContain('data-decision="pending"');
    expect(html).toContain("decision-neutral");
    expect(html).toContain("pending is not a pass");
    expect(isAllowed("pending")).toBe(false);
  });

  it("fails closed for missing and unrecognized decisions", () => {
    for (const value of [undefined, "unexpected"]) {
      const html = renderToStaticMarkup(<DecisionBadge value={value} />);
      expect(html).toContain('data-decision="unknown"');
      expect(html).toContain("decision-neutral");
      expect(html).toContain("Unknown decision");
      expect(html).toContain("treat it as not allowed");
      expect(isAllowed(value)).toBe(false);
    }
  });
});

describe("EvaluationTable decisions", () => {
  it("fails closed when the API omits a decision", () => {
    const html = renderToStaticMarkup(
      <EvaluationTable evaluations={[{ run_id: "run-1", state: "running" }]} />,
    );

    expect(html).toContain("Unknown decision");
    expect(html).toContain("treat it as not allowed");
    expect(html).not.toContain("Open report");
    expect(html).toContain('role="region"');
  });
});
