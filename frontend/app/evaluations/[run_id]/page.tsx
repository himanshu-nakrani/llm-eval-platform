import type { Metadata } from "next";
import Link from "next/link";

import { ArmPinCard } from "@/components/arm-pin-card";
import { CaseResults } from "@/components/case-results";
import { DecisionPanel } from "@/components/decision-panel";
import { NonReplayableWarning } from "@/components/retention-warning";
import { ErrorNotice, PageHeader, StateBadge } from "@/components/ui";
import { getEvaluation, getEvaluationDecision } from "@/lib/api";
import { formatDateTime, formatSignedPoints } from "@/lib/format";

export const dynamic = "force-dynamic";
export const metadata: Metadata = { title: "Evaluation report" };

export default async function EvaluationDetailPage({
  params,
}: {
  params: Promise<{ run_id: string }>;
}) {
  const { run_id: runId } = await params;
  const [detailResult, decisionResult] = await Promise.allSettled([
    getEvaluation(runId),
    getEvaluationDecision(runId),
  ]);

  if (detailResult.status === "rejected") {
    return (
      <div className="page-stack">
        <PageHeader eyebrow="Frozen evaluation" title={runId} actions={<Link className="button button-secondary" href="/evaluations">Back to evaluations</Link>} />
        <ErrorNotice error={detailResult.reason} title="Evaluation detail could not be loaded" />
        {decisionResult.status === "rejected" ? <ErrorNotice error={decisionResult.reason} title="Decision could not be loaded" /> : null}
      </div>
    );
  }

  const detail = detailResult.value;
  return (
    <div className="page-stack">
      <PageHeader
        eyebrow="Frozen evaluation"
        title={detail.run_id}
        description={`${detail.dataset.id} · revision ${detail.dataset.revision} · created ${formatDateTime(detail.created_at)}`}
        actions={
          <div className="button-row">
            <StateBadge state={detail.state} />
            <Link className="button button-secondary" href={`/reviews?run_id=${encodeURIComponent(detail.run_id)}`}>Review run</Link>
            <Link className="button button-secondary" href="/evaluations">All runs</Link>
          </div>
        }
      />

      {decisionResult.status === "rejected" ? (
        <>
          <ErrorNotice error={decisionResult.reason} title="Decision could not be loaded" />
          {detail.non_replayable === true ? <NonReplayableWarning /> : null}
        </>
      ) : <DecisionPanel decision={decisionResult.value} detail={detail} />}

      <section aria-labelledby="frozen-pins-title">
        <div className="section-heading"><div><p className="eyebrow">Replay identity</p><h2 id="frozen-pins-title">Frozen run pins</h2><p className="muted">These values identify the exact comparison; later dataset edits do not rewrite this run.</p></div></div>
        <dl className="metadata-grid panel">
          <div><dt>Dataset</dt><dd>{detail.dataset.id}</dd></div>
          <div><dt>Dataset revision</dt><dd>{detail.dataset.revision}</dd></div>
          <div><dt>Rubric revision</dt><dd>{detail.rubric_revision}</dd></div>
          <div><dt>Grader revision</dt><dd>{detail.grader_revision}</dd></div>
          <div><dt>Gate policy revision</dt><dd>{detail.gate.policy_revision}</dd></div>
          <div><dt>Non-inferiority lower bound</dt><dd>{formatSignedPoints(-detail.gate.tolerance_points / 100)}</dd></div>
          <div><dt>Mandatory categories</dt><dd>{detail.gate.mandatory_categories.length > 0 ? detail.gate.mandatory_categories.join(", ") : "None configured"}</dd></div>
        </dl>
        <div className="form-grid two-columns section-space">
          <ArmPinCard title="Baseline arm" pin={detail.baseline} />
          <ArmPinCard title="Candidate arm" pin={detail.candidate} />
        </div>
      </section>

      <CaseResults detail={detail} />
    </div>
  );
}
