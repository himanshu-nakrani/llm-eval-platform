import { validateHttpAdapterUrl } from "@/lib/privacy";
import type { JsonObject } from "@/lib/types";

const FIXTURE_REF = /^sha256:[0-9a-f]{64}$/;
const SAFE_CODE = /^[a-z][a-z0-9_]{0,63}$/;
const SAFE_ID = /^[A-Za-z0-9_.:-]{1,128}$/;
const SAFE_PATH = /^[A-Za-z0-9_.\[\]-]{1,128}$/;
const HASH = /^(?:sha256:)?[0-9a-f]{64}$/;

export function isFixtureRef(value: unknown): value is string {
  return typeof value === "string" && FIXTURE_REF.test(value);
}

export function safeAdapterOrigin(value: string): string | null {
  const result = validateHttpAdapterUrl(value);
  return result.success
    ? `${result.url.origin}${result.url.pathname}`
    : null;
}

export function safeProviderError(value: unknown): string {
  if (typeof value === "string" && SAFE_CODE.test(value)) {
    return value;
  }
  return "provider_error_details_withheld";
}

export function formatScoreValue(value: unknown): string {
  if (value === null || value === undefined) return "Not reported";
  if (typeof value === "boolean") return String(value);
  if (typeof value === "number") {
    return Number.isFinite(value) ? String(value) : "Not reported";
  }
  return value === "pass" || value === "fail" || value === "needs_review" || value === "available"
    ? value
    : "Reported value withheld";
}

function safeString(value: unknown, pattern: RegExp): string | undefined {
  return typeof value === "string" && pattern.test(value) ? value : undefined;
}

function safeNumber(value: unknown): number | boolean | undefined {
  if (typeof value === "boolean") return value;
  return typeof value === "number" && Number.isFinite(value) ? value : undefined;
}

function safeArray(
  value: unknown,
  pattern: RegExp,
  limit = 50,
): string[] | undefined {
  if (!Array.isArray(value)) return undefined;
  const result = value
    .slice(0, limit)
    .map((item) => safeString(item, pattern))
    .filter((item): item is string => item !== undefined);
  return result.length > 0 ? result : undefined;
}

/** Project server evidence onto non-content metadata before rendering it. */
export function allowlistScoreEvidence(
  evidence: JsonObject | undefined,
  depth = 0,
): JsonObject {
  if (!evidence || depth > 3) return {};
  const clean: JsonObject = {};

  for (const key of ["threshold", "observed", "denominator", "passed", "critical"] as const) {
    const value = safeNumber(evidence[key]);
    if (value !== undefined) clean[key] = value;
  }
  for (const key of ["rule", "status", "slice", "arm", "reason"] as const) {
    const value = safeString(evidence[key], SAFE_CODE);
    if (value !== undefined) clean[key] = value;
  }
  for (const key of ["example_case_ids", "example_span_ids", "span_ids"] as const) {
    const value = safeArray(evidence[key], SAFE_ID);
    if (value !== undefined) clean[key] = value;
  }
  const mismatchPaths = safeArray(evidence.mismatch_paths, SAFE_PATH);
  if (mismatchPaths !== undefined) clean.mismatch_paths = mismatchPaths;

  for (const key of ["fixture_ref", "output_ref"] as const) {
    if (isFixtureRef(evidence[key])) clean[key] = evidence[key];
  }
  for (const key of ["arguments_sha256", "expected_sha256", "observed_sha256"] as const) {
    const value = safeString(evidence[key], HASH);
    if (value !== undefined) clean[key] = value;
  }

  if (evidence.check_counts && typeof evidence.check_counts === "object") {
    const counts = evidence.check_counts as JsonObject;
    const total = safeNumber(counts.total);
    const failed = safeNumber(counts.failed);
    if (total !== undefined || failed !== undefined) {
      clean.check_counts = {
        ...(total !== undefined ? { total } : {}),
        ...(failed !== undefined ? { failed } : {}),
      };
    }
  }

  for (const key of ["failed_rules", "passed_rules"] as const) {
    if (!Array.isArray(evidence[key])) continue;
    const rules = evidence[key]
      .slice(0, 50)
      .map((item) => {
        const candidate = typeof item === "object" && item !== null
          ? (item as JsonObject).rule
          : item;
        return safeString(candidate, SAFE_CODE);
      })
      .filter((item): item is string => item !== undefined);
    if (rules.length > 0) clean[key] = rules;
  }

  if (Array.isArray(evidence.checks)) {
    const checks = evidence.checks
      .slice(0, 50)
      .filter((item): item is JsonObject => typeof item === "object" && item !== null)
      .map((item) => allowlistScoreEvidence(item, depth + 1))
      .filter((item) => Object.keys(item).length > 0);
    if (checks.length > 0) clean.checks = checks;
  }

  return clean;
}
