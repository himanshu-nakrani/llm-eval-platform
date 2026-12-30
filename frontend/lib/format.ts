const numberFormatter = new Intl.NumberFormat("en-US", {
  maximumFractionDigits: 2,
});

const costFormatter = new Intl.NumberFormat("en-US", {
  maximumFractionDigits: 8,
});

export function formatNumber(value: number | null | undefined): string {
  return value == null || !Number.isFinite(value)
    ? "Not reported"
    : numberFormatter.format(value);
}

export function formatPercent(
  value: number | null | undefined,
  digits = 1,
): string {
  if (value == null || !Number.isFinite(value)) {
    return "Not reported";
  }
  return `${(value * 100).toFixed(digits)}%`;
}

export function formatSignedPoints(
  value: number | null | undefined,
  digits = 1,
): string {
  if (value == null || !Number.isFinite(value)) {
    return "Not reported";
  }
  const points = value * 100;
  const normalized = Object.is(points, -0) ? 0 : points;
  const sign = normalized > 0 ? "+" : "";
  return `${sign}${normalized.toFixed(digits)} pp`;
}

export function formatDeltaInterval(
  interval: readonly [number, number] | null | undefined,
): string {
  if (
    !interval ||
    interval.length !== 2 ||
    !interval.every((value) => Number.isFinite(value))
  ) {
    return "Not available";
  }
  return `[${formatSignedPoints(interval[0])}, ${formatSignedPoints(interval[1])}]`;
}

export function formatMilliseconds(value: number | null | undefined): string {
  return value == null || !Number.isFinite(value)
    ? "Not reported"
    : `${numberFormatter.format(value)} ms`;
}

export function formatP95Latency(value: number | null | undefined): string {
  return formatMilliseconds(value);
}

export function formatCost(value: number | null | undefined): string {
  if (value == null || !Number.isFinite(value)) {
    return "Not reported";
  }
  if (value !== 0 && Math.abs(value) < 0.00000001) {
    return value.toExponential(2);
  }
  return costFormatter.format(value);
}

export function formatDateTime(value: string | null | undefined): string {
  if (!value) {
    return "Not reported";
  }
  const date = new Date(value);
  if (Number.isNaN(date.getTime())) {
    return "Not reported";
  }
  return `${new Intl.DateTimeFormat("en-US", {
    dateStyle: "medium",
    timeStyle: "short",
    timeZone: "UTC",
  }).format(date)} UTC`;
}
