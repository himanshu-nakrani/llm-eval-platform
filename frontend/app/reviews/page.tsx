import type { Metadata } from "next";
import Link from "next/link";

import { DecisionBadge } from "@/components/decision-badge";
import { ReviewForm } from "@/components/review-form";
import { Badge, EmptyState, ErrorNotice, PageHeader } from "@/components/ui";
import { getEvaluation, getEvaluationDecision, getEvaluations, getReviews } from "@/lib/api";
import { evaluationCases } from "@/lib/evaluation";
import { formatDateTime, formatNumber } from "@/lib/format";
import type {
  EvaluationDecision,
  EvaluationDetail,
  EvaluationSummary,
} from "@/lib/types";

export const dynamic = "force-dynamic";
export const metadata: Metadata = { title: "Reviews" };

type SearchParams = Promise<{
  run_id?: string | string[];
  case_id?: string | string[];
}>;

interface RunReport {
  summary: EvaluationSummary;
  decision?: EvaluationDecision;
  detail?: EvaluationDetail;
  error?: unknown;
}

export default async function ReviewsPage({ searchParams }: { searchParams: SearchParams }) {
  const query = await searchParams;
  const initialRunId = Array.isArray(query.run_id) ? query.run_id[0] ?? "" : query.run_id ?? "";
  const initialCaseId = Array.isArray(query.case_id) ? query.case_id[0] ?? "" : query.case_id ?? "";
  const [reviewsResult, evaluationsResult] = await Promise.allSettled([
    getReviews(),
    getEvaluations(),
  ]);
  const evaluations = evaluationsResult.status === "fulfilled" ? evaluationsResult.value.evaluations : [];

  const reports: RunReport[] = await Promise.all(
    evaluations.map(async (summary): Promise<RunReport> => {
      if (summary.decision && summary.decision !== "needs_review") {
        return { summary };
      }

      let decision: EvaluationDecision;
      try {
        decision = await getEvaluationDecision(summary.run_id);
      } catch (error) {
        return { summary, error };
      }
      if (decision.decision !== "needs_review") {
        return { summary, decision };
      }

      try {
        const detail = await getEvaluation(summary.run_id);
        return { summary, decision, detail };
      } catch (error) {
        return { summary, decision, error };
      }
    }),
  );

  const queue = reports.filter(
    (report) =>
      (report.decision?.decision ?? report.summary.decision) === "needs_review",
  );
  const caseIdsByRun: Record<string, string[]> = {};
  for (const report of reports) {
    if (report.detail) {
      caseIdsByRun[report.summary.run_id] = evaluationCases(report.detail).map((result) => result.case_id);
    }
  }
  const reviews = reviewsResult.status === "fulfilled" ? reviewsResult.value.reviews : [];

  return (
    <div className="page-stack">
      <PageHeader eyebrow="Human adjudication" title="Review queue" description="Runs labeled needs_review remain non-passing until a reviewer appends a reasoned decision. Automated scores stay intact." />

      <section aria-labelledby="queue-title">
        <div className="section-heading"><div><h2 id="queue-title">Runs requiring review</h2><p className="muted">Queue entries come from current API decisions, not local demo state.</p></div></div>
        {evaluationsResult.status === "rejected" ? (
          <ErrorNotice error={evaluationsResult.reason} title="The review queue could not be loaded" />
        ) : null}
        {reports.filter((report) => report.error).map((report) => (
          <ErrorNotice key={report.summary.run_id} error={report.error} title={`Review evidence could not be loaded for ${report.summary.run_id}`} />
        ))}
        {evaluationsResult.status === "fulfilled" && queue.length === 0 ? (
          <EmptyState title="No runs currently labeled needs_review">
            No review decision was returned by the API. Any loading errors above may hide additional queue entries.
          </EmptyState>
        ) : (
          <div className="queue-list">
            {queue.map((report) => {
              const decisionValue = report.decision?.decision ?? report.summary.decision;
              const exampleIds = [
                ...(report.decision?.example_case_ids ?? []),
                ...(report.decision?.failed_rules.flatMap((rule) => rule.example_case_ids ?? []) ?? []),
              ];
              const uniqueExampleIds = [...new Set(exampleIds)];
              const firstCaseId = uniqueExampleIds[0];
              const reviewHref = `/reviews?run_id=${encodeURIComponent(report.summary.run_id)}${firstCaseId ? `&case_id=${encodeURIComponent(firstCaseId)}` : ""}`;
              return (
                <article className="panel queue-card" key={report.summary.run_id}>
                  <div className="section-heading">
                    <div><h3><Link className="text-link" href={`/evaluations/${encodeURIComponent(report.summary.run_id)}`}>{report.summary.run_id}</Link></h3><p className="muted">Created {formatDateTime(report.summary.created_at)}</p></div>
                    <DecisionBadge value={decisionValue} />
                  </div>
                  {report.decision ? (
                    <>
                      <p><strong>Evidence:</strong> {formatNumber(report.decision.completed)} / {formatNumber(report.decision.expected)} cases completed.</p>
                      {report.decision.failed_rules.length > 0 ? (
                        <ul className="evidence-list">
                          {report.decision.failed_rules.map((rule, index) => (
                            <li key={`${rule.rule}-${index}`}><code>{rule.rule}</code> · observed {rule.observed} · threshold {rule.threshold} · denominator {rule.denominator} · slice {rule.slice}</li>
                          ))}
                        </ul>
                      ) : <p className="muted">No failed rule was returned; inspect the interval and evidence completion in the run report.</p>}
                    </>
                  ) : <p className="muted">The run list labeled this run needs_review, but its current decision detail is unavailable.</p>}
                  <div className="reference-list">
                    <h4>Example cases</h4>
                    {uniqueExampleIds.length > 0 ? <p>{uniqueExampleIds.join(", ")}</p> : <p className="muted">No example case IDs reported.</p>}
                  </div>
                  <div className="button-row">
                    <Link className="button button-secondary" href={`/evaluations/${encodeURIComponent(report.summary.run_id)}`}>Open evidence</Link>
                    <Link className="button button-primary" href={reviewHref}>Adjudicate{firstCaseId ? " example" : " run"}</Link>
                  </div>
                </article>
              );
            })}
          </div>
        )}
      </section>

      <ReviewForm
        runIds={evaluations.map((evaluation) => evaluation.run_id)}
        caseIdsByRun={caseIdsByRun}
        initialRunId={initialRunId}
        initialCaseId={initialCaseId}
      />

      <section aria-labelledby="review-history-title">
        <div className="section-heading"><div><h2 id="review-history-title">Append-only review history</h2><p className="muted">Reviewer identity and timestamps are resolved and stored by the API.</p></div></div>
        {reviewsResult.status === "rejected" ? (
          <ErrorNotice error={reviewsResult.reason} title="Review history could not be loaded" />
        ) : reviews.length === 0 ? (
          <EmptyState title="No adjudications reported">The API returned no reviews. New reasons will appear here after they are appended.</EmptyState>
        ) : (
          <div className="table-scroll" role="region" tabIndex={0} aria-label="Scrollable adjudication history">
            <table>
              <thead><tr><th scope="col">Review</th><th scope="col">Run and case</th><th scope="col">Value</th><th scope="col">Reviewer</th><th scope="col">Reason</th><th scope="col">Created</th></tr></thead>
              <tbody>
                {reviews.map((review) => (
                  <tr key={review.id}>
                    <th scope="row"><code>{review.id}</code></th>
                    <td><Link className="text-link" href={`/evaluations/${encodeURIComponent(review.run_id)}`}>{review.run_id}</Link><br /><span>{review.case_id}</span></td>
                    <td><Badge tone={review.adjudicated_value === "pass" ? "positive" : "critical"}>{review.adjudicated_value}</Badge></td>
                    <td>{review.reviewer_id}</td>
                    <td>{review.reason}</td>
                    <td>{formatDateTime(review.created_at)}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </section>
    </div>
  );
}
