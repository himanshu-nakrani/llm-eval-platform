import type { Metadata } from "next";
import Link from "next/link";

import { FixtureForm, RevisionEditor } from "@/components/dataset-forms";
import { Badge, EmptyState, ErrorNotice, JsonBlock, PageHeader } from "@/components/ui";
import { getDataset } from "@/lib/api";
import { ApiError } from "@/lib/errors";
import { formatDateTime, formatNumber } from "@/lib/format";
import type { CaseRecord } from "@/lib/types";

export const dynamic = "force-dynamic";
export const metadata: Metadata = { title: "Dataset revisions" };

type SearchParams = Promise<{ revision?: string | string[] }>;

export default async function DatasetDetailPage({
  params,
  searchParams,
}: {
  params: Promise<{ dataset_id: string }>;
  searchParams: SearchParams;
}) {
  const { dataset_id: datasetId } = await params;
  const query = await searchParams;
  try {
    const requestedRevision = Array.isArray(query.revision) ? query.revision[0] : query.revision;
    let revision: number | undefined;
    if (requestedRevision !== undefined) {
      revision = Number(requestedRevision);
      if (
        requestedRevision.trim() === "" ||
        !Number.isSafeInteger(revision) ||
        revision < 0
      ) {
        throw new ApiError(
          400,
          "invalid_revision",
          "Dataset revision must be a non-negative integer.",
          null,
        );
      }
    }

    const dataset = await getDataset(datasetId, revision);
    const revisions = [...dataset.revisions].sort((left, right) => right.revision - left.revision);
    const selectedRevision = dataset.selected_revision ?? revision ?? dataset.current_revision;
    const selected = revisions.find((item) => item.revision === selectedRevision);
    const nestedCases = revisions.flatMap((item) => item.cases ?? []);
    const allCases: CaseRecord[] = dataset.cases ?? nestedCases;
    const selectedCases: CaseRecord[] =
      dataset.cases ??
      selected?.cases ??
      allCases.filter((item) =>
        item.revision === undefined
          ? selectedRevision === dataset.current_revision
          : item.revision === selectedRevision,
      );

    return (
      <div className="page-stack">
        <PageHeader
          eyebrow="Immutable dataset"
          title={dataset.name}
          description={`${dataset.id} · current revision ${dataset.current_revision}. Cases and manifests are append-only.`}
          actions={<Link className="button button-secondary" href="/datasets">Back to datasets</Link>}
        />

        <section aria-labelledby="revisions-title">
          <div className="section-heading"><div><h2 id="revisions-title">Revisions</h2><p className="muted">Select a manifest to inspect its frozen cases or load an editable copy.</p></div></div>
          {revisions.length === 0 ? (
            <EmptyState title="No revisions reported">Use the editor below to submit the first case manifest.</EmptyState>
          ) : (
            <div className="table-scroll" role="region" tabIndex={0} aria-label="Scrollable dataset revisions">
              <table>
                <thead><tr><th scope="col">Revision</th><th scope="col">Manifest hash</th><th scope="col">Cases</th><th scope="col">Created by</th><th scope="col">Created</th></tr></thead>
                <tbody>
                  {revisions.map((revision) => (
                    <tr key={revision.revision} aria-current={revision.revision === selectedRevision ? "true" : undefined}>
                      <th scope="row"><Link className="text-link" href={`/datasets/${encodeURIComponent(dataset.id)}?revision=${revision.revision}`}>Revision {revision.revision}</Link></th>
                      <td><code className="hash-text">{revision.manifest_hash}</code></td>
                      <td>{revision.case_count === undefined ? formatNumber(revision.cases?.length) : formatNumber(revision.case_count)}</td>
                      <td>{revision.created_by ?? "Not reported"}</td>
                      <td>{formatDateTime(revision.created_at)}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          )}
        </section>

        <section aria-labelledby="cases-title">
          <div className="section-heading"><div><p className="eyebrow">Frozen manifest</p><h2 id="cases-title">Cases in revision {Number.isFinite(selectedRevision) ? selectedRevision : "not reported"}</h2></div></div>
          {!selected ? (
            <p className="notice notice-warning" role="alert">The requested revision was not returned by the API. No cases are inferred from another revision.</p>
          ) : selectedCases.length === 0 ? (
            <EmptyState title="No cases reported for this revision">The manifest contains no case records in this response.</EmptyState>
          ) : (
            <div className="case-list">
              {selectedCases.map((caseRecord) => (
                <article className="panel case-record" id={`case-${encodeURIComponent(caseRecord.id)}`} key={`${caseRecord.revision ?? selectedRevision}-${caseRecord.id}`}>
                  <div className="section-heading">
                    <div><p className="eyebrow">{caseRecord.category}</p><h3>{caseRecord.id}</h3></div>
                    <div className="badge-row">
                      {caseRecord.mandatory ? <Badge tone="warning">Mandatory</Badge> : <Badge>Optional</Badge>}
                      <Badge tone="positive">{caseRecord.redaction_state}</Badge>
                      <Badge tone="positive">Payload approved</Badge>
                    </div>
                  </div>
                  <dl className="metadata-grid">
                    <div><dt>Case revision</dt><dd>{caseRecord.revision ?? selectedRevision}</dd></div>
                    <div><dt>Fixture</dt><dd>{caseRecord.fixture_ref ? <code>{caseRecord.fixture_ref}</code> : "Not reported"}</dd></div>
                    <div><dt>Source trace</dt><dd>{caseRecord.source_trace_id ? <Link className="text-link" href={`/traces/${encodeURIComponent(caseRecord.source_trace_id)}`}>{caseRecord.source_trace_id}</Link> : "Not reported"}</dd></div>
                  </dl>
                  <div className="reference-list">
                    <h4>Permitted references</h4>
                    {caseRecord.permitted_refs.length > 0 ? <ul>{caseRecord.permitted_refs.map((ref) => <li key={ref}><code>{ref}</code></li>)}</ul> : <p className="muted">None reported.</p>}
                  </div>
                  <details className="case-evidence">
                    <summary>Input and expected behavior</summary>
                    <div className="form-grid two-columns section-space">
                      <JsonBlock value={caseRecord.input} label="Input" />
                      <JsonBlock value={caseRecord.expected} label="Expected" />
                    </div>
                  </details>
                </article>
              ))}
            </div>
          )}
        </section>

        <FixtureForm />
        <RevisionEditor
          datasetId={dataset.id}
          currentRevision={dataset.current_revision}
          revisions={revisions}
          cases={allCases}
        />
      </div>
    );
  } catch (error) {
    return (
      <div className="page-stack">
        <PageHeader eyebrow="Immutable dataset" title={datasetId} actions={<Link className="button button-secondary" href="/datasets">Back to datasets</Link>} />
        <ErrorNotice error={error} title="Dataset could not be loaded" />
      </div>
    );
  }
}
