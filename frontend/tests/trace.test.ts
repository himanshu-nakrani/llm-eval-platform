import { describe, expect, it } from "vitest";

import { buildTraceLayout } from "@/lib/trace";
import type { Span } from "@/lib/types";

function makeSpan(
  spanId: string,
  startedAt: string,
  elapsedMs: number,
  parentId: string | null = null,
): Span {
  return {
    trace_id: "trace-test",
    span_id: spanId,
    parent_id: parentId,
    kind: "request",
    name: spanId,
    started_at: startedAt,
    elapsed_ms: elapsedMs,
    status: "ok",
    attributes: {},
  };
}

const at = (seconds: number) =>
  new Date(Date.UTC(2026, 0, 1, 0, 0, seconds)).toISOString();

describe("buildTraceLayout", () => {
  it("attaches children that arrive before parents and flattens in parent-first order", () => {
    const layout = buildTraceLayout([
      makeSpan("grandchild", at(3), 5, "child"),
      makeSpan("child", at(1), 20, "root"),
      makeSpan("root", at(0), 100),
    ]);

    expect(layout.roots.map((node) => node.span.span_id)).toEqual(["root"]);
    expect(layout.roots[0]?.children.map((node) => node.span.span_id)).toEqual(["child"]);
    expect(layout.rows.map((row) => row.node.span.span_id)).toEqual([
      "root",
      "child",
      "grandchild",
    ]);
    expect(layout.rows.map((row) => row.node.depth)).toEqual([0, 1, 2]);
  });

  it("sorts siblings by start time and then span ID", () => {
    const layout = buildTraceLayout([
      makeSpan("sibling-b", at(1), 5, "root"),
      makeSpan("root", at(0), 100),
      makeSpan("sibling-a", at(1), 5, "root"),
      makeSpan("sibling-first", at(0.5), 5, "root"),
    ]);

    expect(layout.roots[0]?.children.map((node) => node.span.span_id)).toEqual([
      "sibling-first",
      "sibling-a",
      "sibling-b",
    ]);
  });

  it("keeps missing parents visible as issue-bearing roots", () => {
    const layout = buildTraceLayout([
      makeSpan("orphan", at(1), 10, "not-returned"),
      makeSpan("root", at(0), 100),
    ]);

    const orphan = layout.rows.find((row) => row.node.span.span_id === "orphan");
    expect(orphan?.node.attachmentIssue).toBe("missing-parent");
    expect(orphan?.node.depth).toBe(0);
    expect(layout.roots.map((node) => node.span.span_id)).toEqual(["root", "orphan"]);
  });

  it("computes timing bars against the full observed trace window", () => {
    const layout = buildTraceLayout([
      makeSpan("child", at(1), 50, "root"),
      makeSpan("root", at(0), 100),
      makeSpan("instant", at(2), 0, "root"),
    ]);

    const root = layout.rows.find((row) => row.node.span.span_id === "root");
    const child = layout.rows.find((row) => row.node.span.span_id === "child");
    const instant = layout.rows.find((row) => row.node.span.span_id === "instant");
    expect(layout.durationMs).toBe(2000);
    expect(root?.offsetPercent).toBe(0);
    expect(root?.widthPercent).toBe(5);
    expect(child?.startOffsetMs).toBe(1000);
    expect(child?.endOffsetMs).toBe(1050);
    expect(child?.offsetPercent).toBe(50);
    expect(child?.widthPercent).toBe(2.5);
    expect(instant?.offsetPercent).toBe(100);
    expect(instant?.widthPercent).toBe(0);
  });

  it("breaks cyclic parent links deterministically instead of recursing forever", () => {
    const layout = buildTraceLayout([
      makeSpan("span-a", at(0), 10, "span-b"),
      makeSpan("span-b", at(1), 10, "span-a"),
    ]);

    expect(layout.rows).toHaveLength(2);
    expect(layout.roots).toHaveLength(1);
    expect(layout.roots[0]?.span.span_id).toBe("span-b");
    expect(layout.roots[0]?.attachmentIssue).toBe("cycle");
  });

  it("returns an honest empty layout", () => {
    const layout = buildTraceLayout([]);
    expect(layout.rows).toEqual([]);
    expect(layout.roots).toEqual([]);
    expect(layout.durationMs).toBe(0);
  });
});
