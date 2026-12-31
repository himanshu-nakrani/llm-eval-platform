import type { Metadata } from "next";
import Link from "next/link";

import { CreateDatasetForm } from "@/components/dataset-forms";
import { EmptyState, ErrorNotice, PageHeader } from "@/components/ui";
import { getDatasets } from "@/lib/api";
import { formatDateTime, formatNumber } from "@/lib/format";

export const dynamic = "force-dynamic";
export const metadata: Metadata = { title: "Datasets" };

export default async function DatasetsPage() {
  try {
    const { datasets } = await getDatasets();
    return (
      <div className="page-stack">
        <PageHeader eyebrow="Versioned evidence" title="Datasets" description="Immutable case revisions become the denominator for every frozen paired run." />
        <div className="content-with-sidebar">
          <section aria-labelledby="dataset-list-title">
            <div className="section-heading"><h2 id="dataset-list-title">Available datasets</h2></div>
            {datasets.length === 0 ? (
              <EmptyState title="No datasets reported">Create a dataset, then append its first approved and redacted case revision.</EmptyState>
            ) : (
              <div className="table-scroll" role="region" tabIndex={0} aria-label="Scrollable dataset list">
                <table>
                  <thead><tr><th scope="col">Dataset</th><th scope="col">Name</th><th scope="col">Current revision</th><th scope="col">Created</th></tr></thead>
                  <tbody>
                    {datasets.map((dataset) => (
                      <tr key={dataset.id}>
                        <th scope="row"><Link className="text-link" href={`/datasets/${encodeURIComponent(dataset.id)}`}>{dataset.id}</Link></th>
                        <td>{dataset.name}</td>
                        <td>{formatNumber(dataset.current_revision)}</td>
                        <td>{formatDateTime(dataset.created_at)}</td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            )}
          </section>
          <CreateDatasetForm />
        </div>
      </div>
    );
  } catch (error) {
    return (
      <div className="page-stack">
        <PageHeader eyebrow="Versioned evidence" title="Datasets" />
        <ErrorNotice error={error} title="Datasets could not be loaded" />
      </div>
    );
  }
}
