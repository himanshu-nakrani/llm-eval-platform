import { JsonBlock } from "@/components/ui";
import { allowlistScoreEvidence } from "@/lib/governed";
import type { JsonObject } from "@/lib/types";

export function ScoreEvidence({ evidence }: { evidence?: JsonObject }) {
  const clean = allowlistScoreEvidence(evidence);
  if (Object.keys(clean).length === 0) {
    return <p className="muted">No non-content evidence metadata reported.</p>;
  }
  return <JsonBlock value={clean} label="Allowlisted evidence metadata" />;
}
