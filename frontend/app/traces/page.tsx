import type { Metadata } from "next";
import Link from "next/link";

import { Badge, EmptyState, ErrorNotice, PageHeader, StateBadge } from "@/components/ui";
import { getTraces } from "@/lib/api";
import { formatDateTime, formatNumber } from "@/lib/format";

export const dynamic = "force-dynamic";
export const metadata: Metadata = { title: "Traces" };

export default async function TracesPage() {
  try {
    const { traces } = await getTraces();
    return (
      <div className="page-stack">
        <PageHeader eyebrow="Observability" title="Traces" description="Parent-linked request evidence with explicit partial state and payload governance." />
        {traces.length === 0 ? (
          <EmptyState title="No traces reported">The API returned no traces for this tenant. Ingest evidence before reviewing a request path.</EmptyState>
        ) : (
          <div className="table-scroll" role="region" tabIndex={0} aria-label="Scrollable trace list">
            <table>
              <thead><tr><th scope="col">Trace</th><th scope="col">State</th><th scope="col">First seen</th><th scope="col">Spans</th><th scope="col">App revision</th><th scope="col">Content governance</th></tr></thead>
              <tbody>
                {traces.map((trace) => (
                  <tr key={trace.trace_id}>
                    <th scope="row"><Link className="text-link" href={`/traces/${encodeURIComponent(trace.trace_id)}`}>{trace.trace_id}</Link></th>
                    <td><StateBadge state={trace.state} /></td>
                    <td>{formatDateTime(trace.first_seen_at)}</td>
                    <td>{formatNumber(trace.span_count)}</td>
                    <td>{trace.app_revision ?? <span className="muted">Not reported</span>}</td>
                    <td><div className="badge-row">
                      <Badge tone={trace.redaction_state === "redacted" ? "positive" : "neutral"}>{trace.redaction_state ?? "Redaction unreported"}</Badge>
                      <Badge tone={trace.payload_approved === true ? "positive" : "neutral"}>
                        {trace.payload_approved === undefined ? "Approval unreported" : trace.payload_approved ? "Payload approved" : "Payload not approved"}
                      </Badge>
                    </div></td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </div>
    );
  } catch (error) {
    return (
      <div className="page-stack">
        <PageHeader eyebrow="Observability" title="Traces" />
        <ErrorNotice error={error} title="Traces could not be loaded" />
      </div>
    );
  }
}
