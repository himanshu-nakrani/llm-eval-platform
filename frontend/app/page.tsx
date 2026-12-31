import Link from "next/link";

import { EvaluationTable } from "@/components/evaluation-table";
import { ReleaseOutcomes } from "@/components/release-outcomes";
import { EmptyState, ErrorNotice, PageHeader } from "@/components/ui";
import { getDatasets, getEvaluations, getTraces } from "@/lib/api";
import { formatNumber } from "@/lib/format";

export const dynamic = "force-dynamic";

export default async function OverviewPage() {
  const [evaluationsResult, datasetsResult, tracesResult] = await Promise.allSettled([
    getEvaluations(),
    getDatasets(),
    getTraces(),
  ]);
  const evaluations = evaluationsResult.status === "fulfilled" ? evaluationsResult.value.evaluations : [];

  return (
    <div className="page-stack">
      <PageHeader
        eyebrow="Private evaluation and observability"
        title="Release evidence, from trace to gate"
        description="Inspect redacted request paths, freeze paired dataset revisions, and explain every allow, block, or review outcome."
        actions={
          <div className="button-row">
            <Link className="button button-primary" href="/evaluations">Open evaluations</Link>
            <Link className="button button-secondary" href="/reviews">Review queue</Link>
          </div>
        }
      />

      {evaluationsResult.status === "fulfilled" ? <ReleaseOutcomes evaluations={evaluations} /> : null}

      <section className="workflow-grid" aria-label="Release evidence workflow">
        <article><span className="step-number">01</span><h2>Capture</h2><p>Follow parent-linked spans and keep unapproved payloads out of view.</p><Link className="text-link" href="/traces">Inspect traces</Link></article>
        <article><span className="step-number">02</span><h2>Freeze</h2><p>Turn approved failures into immutable cases and pin both execution arms.</p><Link className="text-link" href="/datasets">Edit datasets</Link></article>
        <article><span className="step-number">03</span><h2>Decide</h2><p>Read paired differences, uncertainty, failed denominators, and appended reviews.</p><Link className="text-link" href="/reviews">Open review queue</Link></article>
      </section>

      <section aria-labelledby="live-summary-title">
        <div className="section-heading"><div><p className="eyebrow">Live API summary</p><h2 id="live-summary-title">Current workbench records</h2></div></div>
        <dl className="summary-grid">
          <div className="summary-card">
            <dt>Evaluation runs</dt>
            <dd>{evaluationsResult.status === "fulfilled" ? formatNumber(evaluations.length) : "Unavailable"}</dd>
            <Link className="text-link" href="/evaluations">View runs</Link>
          </div>
          <div className="summary-card">
            <dt>Datasets</dt>
            <dd>{datasetsResult.status === "fulfilled" ? formatNumber(datasetsResult.value.datasets.length) : "Unavailable"}</dd>
            <Link className="text-link" href="/datasets">View datasets</Link>
          </div>
          <div className="summary-card">
            <dt>Traces</dt>
            <dd>{tracesResult.status === "fulfilled" ? formatNumber(tracesResult.value.traces.length) : "Unavailable"}</dd>
            <Link className="text-link" href="/traces">View traces</Link>
          </div>
        </dl>
        {datasetsResult.status === "rejected" ? <ErrorNotice error={datasetsResult.reason} title="Datasets could not be loaded" /> : null}
        {tracesResult.status === "rejected" ? <ErrorNotice error={tracesResult.reason} title="Traces could not be loaded" /> : null}
      </section>

      <section aria-labelledby="recent-runs-title">
        <div className="section-heading"><div><p className="eyebrow">Release activity</p><h2 id="recent-runs-title">Evaluation runs</h2></div></div>
        {evaluationsResult.status === "rejected" ? (
          <ErrorNotice error={evaluationsResult.reason} title="Evaluations could not be loaded" />
        ) : evaluations.length === 0 ? (
          <EmptyState title="No evaluation runs reported" href="/evaluations" actionLabel="Submit a frozen run">
            The API returned no runs. No release outcome is inferred from an empty list.
          </EmptyState>
        ) : <EvaluationTable evaluations={evaluations} />}
      </section>
    </div>
  );
}
