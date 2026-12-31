import Link from "next/link";

import { decisionDescription, decisionLabel, decisionTone, normalizeDecision } from "@/lib/decision";
import { formatNumber } from "@/lib/format";
import type { EvaluationSummary } from "@/lib/types";

const decisions = ["allowed", "blocked", "needs_review", "pending", "unknown"] as const;

export function ReleaseOutcomes({ evaluations }: { evaluations: EvaluationSummary[] }) {
  const counts: Record<(typeof decisions)[number], number> = {
    allowed: 0,
    blocked: 0,
    needs_review: 0,
    pending: 0,
    unknown: 0,
  };
  for (const evaluation of evaluations) {
    counts[normalizeDecision(evaluation.decision)] += 1;
  }

  return (
    <section aria-labelledby="release-outcomes-title">
      <div className="section-heading">
        <div>
          <p className="eyebrow">Current release posture</p>
          <h2 id="release-outcomes-title">Evaluation outcomes</h2>
          <p className="muted">Counts cover returned runs only. Missing or unrecognized decisions remain unknown, never allowed.</p>
        </div>
        <Link className="text-link" href="/evaluations">Open run history</Link>
      </div>
      <dl className="outcome-grid">
        {decisions.map((decision) => (
          <div
            className={`outcome-card decision-${decisionTone(decision)}`}
            data-decision={decision}
            key={decision}
          >
            <dt>{decisionLabel(decision)}</dt>
            <dd>{formatNumber(counts[decision])}</dd>
            <p>{decisionDescription(decision)}</p>
          </div>
        ))}
      </dl>
    </section>
  );
}
