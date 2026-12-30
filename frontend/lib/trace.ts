import type { Span } from "@/lib/types";

export interface SpanNode {
  span: Span;
  children: SpanNode[];
  depth: number;
  attachmentIssue: "missing-parent" | "cycle" | null;
}

export interface SpanLayoutRow {
  node: SpanNode;
  startOffsetMs: number;
  endOffsetMs: number;
  offsetPercent: number;
  widthPercent: number;
}

export interface TraceLayout {
  rows: SpanLayoutRow[];
  roots: SpanNode[];
  durationMs: number;
  traceStartMs: number;
}

function compareSpans(left: Span, right: Span): number {
  const timing = Date.parse(left.started_at) - Date.parse(right.started_at);
  return timing || left.span_id.localeCompare(right.span_id);
}

function clampPercent(value: number): number {
  return Math.min(100, Math.max(0, value));
}

function createsCycle(
  spanId: string,
  parentId: string,
  parents: ReadonlyMap<string, string | null>,
): boolean {
  let cursor: string | null | undefined = parentId;
  const visited = new Set<string>();
  while (cursor) {
    if (cursor === spanId || visited.has(cursor)) {
      return true;
    }
    visited.add(cursor);
    cursor = parents.get(cursor);
  }
  return false;
}

export function buildTraceLayout(spans: Span[]): TraceLayout {
  const ordered = [...spans].sort(compareSpans);
  const nodes = new Map<string, SpanNode>(
    ordered.map((span) => [
      span.span_id,
      { span, children: [], depth: 0, attachmentIssue: null },
    ]),
  );
  const parents = new Map<string, string | null>();
  const roots: SpanNode[] = [];

  for (const span of ordered) {
    const node = nodes.get(span.span_id)!;
    const parentId = span.parent_id;
    const parent = parentId ? nodes.get(parentId) : undefined;

    if (parent && parentId !== span.span_id) {
      if (createsCycle(span.span_id, parentId!, parents)) {
        node.attachmentIssue = "cycle";
        roots.push(node);
        parents.set(span.span_id, null);
      } else {
        parent.children.push(node);
        parents.set(span.span_id, parentId);
      }
    } else {
      if (parentId) {
        node.attachmentIssue = parentId === span.span_id ? "cycle" : "missing-parent";
      }
      roots.push(node);
      parents.set(span.span_id, null);
    }
  }

  const sortTree = (node: SpanNode) => {
    node.children.sort((left, right) => compareSpans(left.span, right.span));
    node.children.forEach(sortTree);
  };
  roots.sort((left, right) => compareSpans(left.span, right.span));
  roots.forEach(sortTree);

  const starts = ordered.map((span) => Date.parse(span.started_at));
  const traceStartMs = ordered.length > 0 ? Math.min(...starts) : 0;
  const traceEndMs = ordered.length > 0
    ? Math.max(...ordered.map((span) => Date.parse(span.started_at) + span.elapsed_ms))
    : 0;
  const durationMs = Math.max(0, traceEndMs - traceStartMs);
  const rows: SpanLayoutRow[] = [];

  const visit = (node: SpanNode, depth: number) => {
    node.depth = depth;
    const start = Date.parse(node.span.started_at);
    const startOffsetMs = start - traceStartMs;
    const endOffsetMs = startOffsetMs + node.span.elapsed_ms;
    rows.push({
      node,
      startOffsetMs,
      endOffsetMs,
      offsetPercent: durationMs > 0 ? clampPercent((startOffsetMs / durationMs) * 100) : 0,
      widthPercent:
        durationMs > 0 ? clampPercent((node.span.elapsed_ms / durationMs) * 100) : 0,
    });
    node.children.forEach((child) => visit(child, depth + 1));
  };
  roots.forEach((root) => visit(root, 0));

  return { rows, roots, durationMs, traceStartMs };
}
