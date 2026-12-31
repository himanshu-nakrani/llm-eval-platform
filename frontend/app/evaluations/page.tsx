import type { Metadata } from "next";

import { EvaluationForm } from "@/components/evaluation-form";
import { EvaluationHistory, parseEvaluationFilters } from "@/components/evaluation-history";
import { EmptyState, ErrorNotice, PageHeader } from "@/components/ui";
import { getDatasets, getEvaluations } from "@/lib/api";

export const dynamic = "force-dynamic";
export const metadata: Metadata = { title: "Evaluations" };

export default async function EvaluationsPage({
  searchParams,
}: {
  searchParams: Promise<Record<string, string | string[] | undefined>>;
}) {
  const [evaluationsResult, datasetsResult] = await Promise.allSettled([
    getEvaluations(),
    getDatasets(),
  ]);
  const evaluations = evaluationsResult.status === "fulfilled" ? evaluationsResult.value.evaluations : [];
  const datasets = datasetsResult.status === "fulfilled" ? datasetsResult.value.datasets : [];
  const filters = parseEvaluationFilters(await searchParams);

  return (
    <div className="page-stack">
      <PageHeader eyebrow="Frozen comparisons" title="Evaluations" description="Submit identical cases to pinned baseline and candidate arms, then inspect the explainable release gate." />
      <section aria-labelledby="run-list-title">
        <div className="section-heading"><h2 id="run-list-title">Run history</h2></div>
        {evaluationsResult.status === "rejected" ? (
          <ErrorNotice error={evaluationsResult.reason} title="Evaluations could not be loaded" />
        ) : evaluations.length === 0 ? (
          <EmptyState title="No evaluation runs reported">The API returned no runs. Queue a frozen comparison below; no outcome is assumed.</EmptyState>
        ) : <EvaluationHistory evaluations={evaluations} filters={filters} />}
      </section>
      {datasetsResult.status === "rejected" ? (
        <ErrorNotice error={datasetsResult.reason} title="Dataset pins could not be loaded" />
      ) : <EvaluationForm datasets={datasets} />}
    </div>
  );
}
