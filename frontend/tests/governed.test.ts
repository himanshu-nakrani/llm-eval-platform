import { describe, expect, it } from "vitest";

import {
  allowlistScoreEvidence,
  formatScoreValue,
  isFixtureRef,
  safeAdapterOrigin,
  safeProviderError,
} from "@/lib/governed";

describe("governed report projections", () => {
  it("keeps metadata while excluding raw content and credentials", () => {
    const secret = "sk-live-rawSecret123";
    const clean = allowlistScoreEvidence({
      rule: "forbidden_citation",
      passed: false,
      observed: 1,
      denominator: 200,
      reason: "provider_timeout",
      span_ids: ["span_1"],
      fixture_ref: `sha256:${"a".repeat(64)}`,
      input: secret,
      output: secret,
      arguments: { query: secret },
      payload: secret,
      provider_error: secret,
      checks: [{ rule: "output_schema", observed: secret, output: secret }],
    });

    expect(clean).toMatchObject({
      rule: "forbidden_citation",
      passed: false,
      observed: 1,
      denominator: 200,
      reason: "provider_timeout",
      span_ids: ["span_1"],
    });
    expect(clean.checks).toEqual([{ rule: "output_schema" }]);
    expect(JSON.stringify(clean)).not.toContain(secret);
    expect(clean).not.toHaveProperty("input");
    expect(clean).not.toHaveProperty("output");
    expect(clean).not.toHaveProperty("arguments");
  });

  it("keeps ordinary tool, customer, and category metadata", () => {
    expect(
      allowlistScoreEvidence({
        rule: "customer_support",
        reason: "pii_leakage",
        failed_rules: ["get_customer", "rotate_api_key"],
      }),
    ).toEqual({
      rule: "customer_support",
      reason: "pii_leakage",
      failed_rules: ["get_customer", "rotate_api_key"],
    });
  });

  it("fails closed for unsafe codes, URLs, refs, and score strings", () => {
    expect(safeProviderError("provider_timeout")).toBe("provider_timeout");
    expect(safeProviderError("raw provider response")).toBe("provider_error_details_withheld");
    expect(safeAdapterOrigin("https://example.test/path")).toBe("https://example.test/path");
    expect(safeAdapterOrigin("https://api.example.com/api/v1")).toBe("https://api.example.com/api/v1");
    expect(safeAdapterOrigin("https://example.com/api")).toBe("https://example.com/api");
    expect(safeAdapterOrigin("https://example.test/path?view=full")).toBeNull();
    expect(safeAdapterOrigin("https://example.test/path?api_key=secret")).toBeNull();
    expect(safeAdapterOrigin("https://example.test/path#fragment")).toBeNull();
    expect(safeAdapterOrigin("https://example.test/sk-live-rawSecret123")).toBeNull();
    expect(safeAdapterOrigin("https://example.test/case_sk-live-rawSecret123")).toBeNull();
    expect(safeAdapterOrigin("https://example.test/api_key=raw-string-key")).toBeNull();
    expect(safeAdapterOrigin("https://user:pass@example.test/path")).toBeNull();
    expect(safeAdapterOrigin("https:///path")).toBeNull();
    expect(safeAdapterOrigin("file:///etc/passwd")).toBeNull();
    expect(isFixtureRef(`sha256:${"a".repeat(64)}`)).toBe(true);
    expect(isFixtureRef("sha256:abc123")).toBe(false);
    expect(formatScoreValue("raw model output")).toBe("Reported value withheld");
    expect(formatScoreValue("pass")).toBe("pass");
  });
});
