import { renderToStaticMarkup } from "react-dom/server";
import { describe, expect, it } from "vitest";

import { DecisionPanel } from "@/components/decision-panel";
import { EvaluationTable } from "@/components/evaluation-table";
import { RetentionTombstoneTable } from "@/components/retention-tombstones";
import { projectRetentionTombstone } from "@/lib/retention";
import type {
  ArmPin,
  EvaluationDecision,
  EvaluationDetail,
  EvaluationSummary,
  RetentionTombstone,
} from "@/lib/types";

const arm: ArmPin = {
  app_revision: "app-v1",
  prompt_revision: "prompt-v1",
  model: "model-v1",
  provider_revision: "provider-v1",
  adapter: { type: "fixture", ref: `sha256:${"a".repeat(64)}` },
};

const detail: EvaluationDetail = {
  run_id: "run-1",
  state: "complete",
  dataset: { id: "dataset-v1", revision: 2 },
  baseline: arm,
  candidate: arm,
  rubric_revision: 1,
  grader_revision: "grader-v1",
  gate: { policy_revision: 1, tolerance_points: 2, mandatory_categories: [] },
};

const decision: EvaluationDecision = {
  run_id: "run-1",
  decision: "allowed",
  state: "complete",
  completed: 1,
  expected: 1,
  failed_rules: [],
  example_case_ids: [],
};

const warningText = [
  "Retention evidence was purged.",
  "This run cannot be replayed.",
  "Any stored decision remains immutable.",
];

describe("non-replayable evaluation rendering", () => {
  it("warns in the decision panel without changing the stored decision badge", () => {
    const html = renderToStaticMarkup(
      <DecisionPanel
        decision={{ ...decision, non_replayable: true }}
        detail={detail}
      />,
    );

    for (const text of warningText) expect(html).toContain(text);
    expect(html).toContain('data-decision="allowed"');
    expect(html).toContain("decision-positive");
    expect(html).not.toContain('data-decision="blocked"');
  });

  it("uses the detail flag when the decision response omits it", () => {
    const html = renderToStaticMarkup(
      <DecisionPanel decision={decision} detail={{ ...detail, non_replayable: true }} />,
    );

    expect(html).toContain("This run cannot be replayed.");
  });

  it("warns only for flagged rows in the evaluation list", () => {
    const evaluations: EvaluationSummary[] = [
      {
        run_id: "run-purged",
        state: "complete",
        decision: "allowed",
        non_replayable: true,
      },
      {
        run_id: "run-replayable",
        state: "complete",
        decision: "blocked",
        non_replayable: false,
      },
    ];
    const html = renderToStaticMarkup(<EvaluationTable evaluations={evaluations} />);

    expect(html.match(/Retention evidence was purged\./g)).toHaveLength(1);
    expect(html).toContain('data-decision="allowed"');
    expect(html).toContain('data-decision="blocked"');
  });
});

describe("content-free tombstone projection", () => {
  it("allowlists audit fields and omits unsafe legacy identifiers and content", () => {
    const tombstone = {
      resource_type: "fixture",
      resource_id: `sha256:${"b".repeat(64)}`,
      reason: "sensitive-legacy-reason",
      actor: "reviewer-1",
      created_at: "2026-12-31T00:00:00+00:00",
      dependent_run_ids: ["run-1", "run/1", "sk-live-rawSecret123"],
      content: "raw-fixture-content-must-not-render",
      api_key: "api-key-must-not-render",
    } as unknown as RetentionTombstone;
    const projected = projectRetentionTombstone(tombstone);

    expect(projected).toEqual({
      resource_type: "fixture",
      resource_id: tombstone.resource_id,
      reason: "redacted",
      actor: "reviewer-1",
      created_at: tombstone.created_at,
      dependent_run_ids: ["run-1"],
    });

    const html = renderToStaticMarkup(<RetentionTombstoneTable tombstones={[projected]} />);
    expect(html).toContain("redacted");
    expect(html).toContain("reviewer-1");
    expect(html).toContain('href="/evaluations/run-1"');
    expect(html).not.toContain("sensitive-legacy-reason");
    expect(html).not.toContain("run/1");
    expect(html).not.toContain("rawSecret123");
    expect(html).not.toContain("raw-fixture-content-must-not-render");
    expect(html).not.toContain("api-key-must-not-render");
  });
});
