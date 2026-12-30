import type { Metadata } from "next";
import Link from "next/link";

import { TraceWaterfall } from "@/components/trace-waterfall";
import { Badge, ErrorNotice, PageHeader, StateBadge } from "@/components/ui";
import { getTrace } from "@/lib/api";
import { formatDateTime } from "@/lib/format";

export const dynamic = "force-dynamic";
export const metadata: Metadata = { title: "Trace detail" };

export default async function TraceDetailPage({
  params,
}: {
  params: Promise<{ trace_id: string }>;
}) {
  const { trace_id: traceId } = await params;
  try {
    const { trace, spans } = await getTrace(traceId);
    return (
      <div className="page-stack">
        <PageHeader
          eyebrow="Trace evidence"
          title={trace.trace_id}
          description="Timing bars use the observed trace window; nested rows follow parent links rather than arrival order."
          actions={<Link className="button button-secondary" href="/traces">Back to traces</Link>}
        />
        <section className="panel" aria-labelledby="trace-metadata-title">
          <div className="section-heading">
            <h2 id="trace-metadata-title">Trace metadata</h2>
            <div className="badge-row">
              <StateBadge state={trace.state} />
              <Badge tone={trace.redaction_state === "redacted" ? "positive" : "warning"}>{trace.redaction_state ?? "Redaction unreported"}</Badge>
              <Badge tone={trace.payload_approved === true ? "positive" : "neutral"}>
                {trace.payload_approved === undefined ? "Approval unreported" : trace.payload_approved ? "Payload approved" : "Payload not approved"}
              </Badge>
            </div>
          </div>
          {trace.state === "partial" ? (
            <p className="notice notice-warning" role="alert">This trace is partial. Missing spans or parents are evidence gaps, not a complete request path.</p>
          ) : null}
          <dl className="metadata-grid">
            <div><dt>First seen</dt><dd>{formatDateTime(trace.first_seen_at)}</dd></div>
            <div><dt>Completed</dt><dd>{formatDateTime(trace.completed_at)}</dd></div>
            <div><dt>Root span</dt><dd>{trace.root_span_id ?? "Not reported"}</dd></div>
            <div><dt>App revision</dt><dd>{trace.app_revision ?? "Not reported"}</dd></div>
            <div><dt>Pseudonymous actor</dt><dd>{trace.pseudonymous_actor_id ?? "Not reported"}</dd></div>
            <div><dt>Returned spans</dt><dd>{spans.length}</dd></div>
          </dl>
        </section>
        <TraceWaterfall spans={spans} />
      </div>
    );
  } catch (error) {
    return (
      <div className="page-stack">
        <PageHeader eyebrow="Trace evidence" title={traceId} actions={<Link className="button button-secondary" href="/traces">Back to traces</Link>} />
        <ErrorNotice error={error} title="Trace could not be loaded" />
      </div>
    );
  }
}
