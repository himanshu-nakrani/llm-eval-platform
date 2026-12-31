import type { CSSProperties } from "react";

import { Badge, EmptyState, JsonBlock } from "@/components/ui";
import { formatMilliseconds, formatNumber } from "@/lib/format";
import { buildTraceLayout } from "@/lib/trace";
import type { Span } from "@/lib/types";

export function TraceWaterfall({ spans }: { spans: Span[] }) {
  const layout = buildTraceLayout(spans);
  if (layout.rows.length === 0) {
    return (
      <EmptyState title="No spans reported">
        The trace exists, but the API returned no span timing evidence.
      </EmptyState>
    );
  }

  const attachmentIssues = layout.rows.filter((row) => row.node.attachmentIssue).length;
  return (
    <section aria-labelledby="waterfall-title">
      <div className="section-heading">
        <div>
          <h2 id="waterfall-title">Span waterfall</h2>
          <p className="muted">
            Ordered by start time within each parent. Total observed window: {formatMilliseconds(layout.durationMs)}.
          </p>
        </div>
      </div>
      {attachmentIssues > 0 ? (
        <p className="notice notice-warning" role="alert">
          {attachmentIssues} span{attachmentIssues === 1 ? "" : "s"} could not be attached to a parent. Missing or cyclic links are shown as roots rather than hidden.
        </p>
      ) : null}
      <div className="waterfall-scroll" role="region" tabIndex={0} aria-label="Scrollable span timing waterfall">
        <div className="waterfall-header" aria-hidden="true">
          <span>Span</span><span>Timing</span><span>Observed window</span>
        </div>
        <ol className="waterfall-list">
          {layout.rows.map(({ node, startOffsetMs, offsetPercent, widthPercent }) => {
            const { span } = node;
            const approvedPayload =
              span.payload_approved === true &&
              span.redaction_state === "redacted" &&
              span.payload !== undefined &&
              span.payload !== null;
            const barOffset = widthPercent === 0
              ? `clamp(0%, ${offsetPercent}%, calc(100% - 3px))`
              : `${offsetPercent}%`;
            return (
              <li className="waterfall-row" key={span.span_id}>
                <div
                  className="span-summary"
                  style={{ "--depth": node.depth } as CSSProperties}
                >
                  <div className="span-title-line">
                    <Badge tone="info">{span.kind}</Badge>
                    <Badge tone={span.status === "ok" ? "positive" : span.status === "error" ? "critical" : "neutral"}>
                      {span.status}
                    </Badge>
                    <strong>{span.name}</strong>
                  </div>
                  <code className="span-id">{span.span_id}</code>
                  <span className="span-parent">
                    {span.parent_id ? `Parent: ${span.parent_id}` : "Root span"}
                  </span>
                  {node.attachmentIssue ? (
                    <span className="text-warning">
                      {node.attachmentIssue === "missing-parent" ? "Parent not present in this trace" : "Cyclic parent link; shown as a root"}
                    </span>
                  ) : null}
                </div>
                <div className="span-timing">
                  <span>{formatMilliseconds(span.elapsed_ms)}</span>
                  <small>+{formatNumber(startOffsetMs)} ms from trace start</small>
                </div>
                <div
                  className="span-track"
                  role="img"
                  aria-label={`${span.name}: ${formatMilliseconds(span.elapsed_ms)}, starting ${formatNumber(startOffsetMs)} milliseconds after trace start`}
                >
                  <span
                    className={`span-bar ${widthPercent === 0 ? "span-bar-zero" : ""}`}
                    style={{ left: barOffset, width: `${widthPercent}%` }}
                  />
                </div>
                <details className="span-evidence">
                  <summary>Metadata and payload governance</summary>
                  <dl className="metadata-grid">
                    <div><dt>Started</dt><dd>{span.started_at}</dd></div>
                    <div><dt>Redaction</dt><dd>{span.redaction_state ?? "Not reported"}</dd></div>
                    <div>
                      <dt>Payload approval</dt>
                      <dd>{span.payload_approved === undefined ? "Not reported" : span.payload_approved ? "Approved" : "Not approved"}</dd>
                    </div>
                  </dl>
                  <JsonBlock value={span.attributes} label="Allowlisted attributes" />
                  {approvedPayload ? (
                    <JsonBlock value={span.payload} label="Approved redacted payload" />
                  ) : (
                    <p className="muted">Payload is not displayed without explicit approval and redacted state.</p>
                  )}
                </details>
              </li>
            );
          })}
        </ol>
      </div>
    </section>
  );
}
