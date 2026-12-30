import { describe, expect, it } from "vitest";

import {
  formatDeltaInterval,
  formatP95Latency,
  formatPercent,
  formatSignedPoints,
} from "@/lib/format";

describe("p95 latency display", () => {
  it("formats the API p95 value as milliseconds with readable grouping", () => {
    expect(formatP95Latency(1234.567)).toBe("1,234.57 ms");
    expect(formatP95Latency(0)).toBe("0 ms");
  });

  it("does not turn missing or invalid p95 evidence into zero", () => {
    expect(formatP95Latency(undefined)).toBe("Not reported");
    expect(formatP95Latency(null)).toBe("Not reported");
    expect(formatP95Latency(Number.NaN)).toBe("Not reported");
  });
});

describe("paired delta display", () => {
  it("converts ratio intervals to signed percentage-point bounds", () => {
    expect(formatDeltaInterval([-0.04, 0.09])).toBe("[-4.0 pp, +9.0 pp]");
    expect(formatDeltaInterval([0, 0.02])).toBe("[0.0 pp, +2.0 pp]");
  });

  it("normalizes negative zero and preserves missing intervals", () => {
    expect(formatSignedPoints(-0)).toBe("0.0 pp");
    expect(formatDeltaInterval(null)).toBe("Not available");
    expect(formatDeltaInterval(undefined)).toBe("Not available");
  });

  it("formats pass rates without confusing ratios and percentage points", () => {
    expect(formatPercent(0.876)).toBe("87.6%");
    expect(formatPercent(undefined)).toBe("Not reported");
  });
});
