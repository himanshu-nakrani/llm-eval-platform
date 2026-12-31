import { containsSensitiveText } from "@/lib/privacy";
import type { RetentionTombstone } from "@/lib/types";

const reasonCodes: Record<string, true> = {
  reviewer_request: true,
  privacy_incident: true,
  legal_erasure: true,
  expired: true,
};
const resourceTypes: Record<string, true> = { fixture: true, trace: true };
const fixtureRefPattern = /^sha256:[0-9a-f]{64}$/;
const opaqueIdPattern = /^[A-Za-z0-9][A-Za-z0-9_.:-]{0,255}$/;

function safeIdentifier(value: string, pattern: RegExp): string {
  return pattern.test(value) && !containsSensitiveText(value) ? value : "redacted";
}

/** Keep only validated, content-free audit fields exposed by the retention API. */
export function projectRetentionTombstone(
  tombstone: RetentionTombstone,
): RetentionTombstone {
  const resourceType = resourceTypes[tombstone.resource_type] === true
    ? tombstone.resource_type
    : "redacted";
  return {
    resource_type: resourceType,
    resource_id: safeIdentifier(
      tombstone.resource_id,
      resourceType === "fixture" ? fixtureRefPattern : opaqueIdPattern,
    ),
    reason: reasonCodes[tombstone.reason] === true ? tombstone.reason : "redacted",
    actor: safeIdentifier(tombstone.actor, opaqueIdPattern),
    created_at: tombstone.created_at,
    dependent_run_ids: tombstone.dependent_run_ids.filter(
      (runId) => safeIdentifier(runId, opaqueIdPattern) === runId,
    ),
  };
}
