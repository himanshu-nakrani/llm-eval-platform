import {
  decisionDescription,
  decisionLabel,
  decisionTone,
  normalizeDecision,
} from "@/lib/decision";

export function DecisionBadge({ value }: { value: string | null | undefined }) {
  const decision = normalizeDecision(value);
  const label = decisionLabel(decision);
  return (
    <span
      className={`badge decision-${decisionTone(decision)}`}
      data-decision={decision}
      title={decisionDescription(decision)}
    >
      {label}
    </span>
  );
}
