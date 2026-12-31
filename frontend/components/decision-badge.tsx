import {
  decisionDescription,
  decisionLabel,
  decisionTone,
  normalizeDecision,
} from "@/lib/decision";

export function DecisionBadge({ value }: { value: string | null | undefined }) {
  const decision = normalizeDecision(value);
  const label = decisionLabel(decision);
  const description = decisionDescription(decision);
  return (
    <span className="decision-badge">
      <span
        className={`badge decision-${decisionTone(decision)}`}
        data-decision={decision}
        title={description}
      >
        {label}
      </span>
      <small className="decision-description">{description}</small>
    </span>
  );
}
