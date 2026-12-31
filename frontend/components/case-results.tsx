import Link from "next/link";

import { Badge, EmptyState } from "@/components/ui";
import { ScoreEvidence } from "@/components/score-evidence";
import { formatScoreValue, safeProviderError } from "@/lib/governed";
import {
  armPass,
  caseReviews,
  evaluationCases,
  outcomeLabel,
  pairedOutcome,
  passLabel,
} from "@/lib/evaluation";
import { formatCost, formatDateTime, formatMilliseconds } from "@/lib/format";
import type { EvaluationCaseResult, EvaluationDetail } from "@/lib/types";

function ArmResultCell({
  result,
  arm,
}: {
  result: EvaluationCaseResult;
  arm: "baseline" | "candidate";
}) {
  const pass = armPass(result, arm);
  const armResult = result[arm];
  return (
    <div className="arm-result">
      <Badge tone={pass === undefined ? "neutral" : pass ? "positive" : "critical"}>{passLabel(pass)}</Badge>
      {armResult?.latency_ms !== undefined ? <small>{formatMilliseconds(armResult.latency_ms)}</small> : null}
      {armResult?.cost !== undefined ? <small>Cost {formatCost(armResult.cost)}</small> : null}
      {armResult?.provider_error ? <small className="text-warning">{safeProviderError(armResult.provider_error)}</small> : null}
    </div>
  );
}

export function CaseResults({ detail }: { detail: EvaluationDetail }) {
  const cases = evaluationCases(detail);
  if (cases.length === 0) {
    return (
      <EmptyState title="No paired case results reported">
        The run metadata is available, but the API returned no per-case scores. Aggregate values are not substituted for missing pairs.
      </EmptyState>
    );
  }

  return (
    <section aria-labelledby="paired-cases-title">
      <div className="section-heading">
        <div><p className="eyebrow">Matched evidence</p><h2 id="paired-cases-title">Paired per-case results</h2><p className="muted">Wins and losses compare candidate with baseline on the same case; equal outcomes are ties.</p></div>
      </div>
      <div className="table-scroll" role="region" tabIndex={0} aria-label="Scrollable paired case results">
        <table className="case-result-table">
          <thead><tr><th scope="col">Case</th><th scope="col">Baseline</th><th scope="col">Candidate</th><th scope="col">Paired outcome</th><th scope="col">Scores and adjudication</th></tr></thead>
          <tbody>
            {cases.map((result, index) => {
              const outcome = pairedOutcome(result);
              const incompletePair = result.outcome === undefined && (
                armPass(result, "baseline") === undefined || armPass(result, "candidate") === undefined
              );
              const revision = result.case_revision ?? result.revision ?? detail.dataset.revision;
              const scores = result.scores && result.scores.length > 0
                ? result.scores
                : [...(result.baseline?.scores ?? []), ...(result.candidate?.scores ?? [])];
              const reviews = caseReviews(detail, result);
              const caseHref = `/datasets/${encodeURIComponent(detail.dataset.id)}?revision=${revision}#case-${encodeURIComponent(result.case_id)}`;
              return (
                <tr key={`${result.case_id}-${revision}-${index}`}>
                  <th scope="row">
                    <Link className="text-link" href={caseHref}>{result.case_id}</Link>
                    <small>{result.category ?? "Category not reported"} · r{revision}</small>
                  </th>
                  <td><ArmResultCell result={result} arm="baseline" /></td>
                  <td><ArmResultCell result={result} arm="candidate" /></td>
                  <td><Badge tone={incompletePair ? "neutral" : outcome === "win" ? "positive" : outcome === "loss" ? "critical" : outcome === "pending" || outcome === "needs_review" ? "warning" : "neutral"}><span data-outcome={incompletePair ? "incomplete" : outcome}>{incompletePair ? "Incomplete pair" : outcomeLabel(outcome)}</span></Badge></td>
                  <td>
                    <details className="result-evidence">
                      <summary>{scores.length} scores · {reviews.length} reviews</summary>
                      <div className="section-space">
                        <h4>Automated scores</h4>
                        {scores.length === 0 ? <p className="muted">No automated scores reported.</p> : (
                          <ul className="evidence-list">
                            {scores.map((score, scoreIndex) => (
                              <li key={`${score.arm}-${score.check_kind}-${score.attempt ?? 0}-${scoreIndex}`}>
                                <div className="badge-row"><Badge tone="info">{score.arm}</Badge><Badge>{score.check_kind}</Badge><strong>{formatScoreValue(score.value)}</strong></div>
                                {score.grader_revision ? <small>Grader {score.grader_revision}{score.attempt === undefined ? "" : ` · attempt ${score.attempt}`}</small> : null}
                                <ScoreEvidence evidence={score.evidence} />
                              </li>
                            ))}
                          </ul>
                        )}
                        <h4>Append-only reviews</h4>
                        {reviews.length === 0 ? <p className="muted">No adjudications reported.</p> : (
                          <ul className="evidence-list">
                            {reviews.map((review) => (
                              <li key={review.id}>
                                <div className="badge-row"><Badge tone={review.adjudicated_value === "pass" ? "positive" : "critical"}>{review.adjudicated_value}</Badge><small>{review.reviewer_id} · {formatDateTime(review.created_at)}</small></div>
                                <p>{review.reason}</p>
                              </li>
                            ))}
                          </ul>
                        )}
                        <Link className="text-link" href={`/reviews?run_id=${encodeURIComponent(detail.run_id)}&case_id=${encodeURIComponent(result.case_id)}`}>Adjudicate this case</Link>
                      </div>
                    </details>
                  </td>
                </tr>
              );
            })}
          </tbody>
        </table>
      </div>
    </section>
  );
}
