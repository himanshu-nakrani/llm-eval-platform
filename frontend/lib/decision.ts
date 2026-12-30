import type { DecisionValue } from "@/lib/types";

export type DecisionTone = "positive" | "critical" | "warning" | "neutral";

export function normalizeDecision(value: string | null | undefined): DecisionValue | "unknown" {
  switch (value) {
    case "pending":
    case "allowed":
    case "blocked":
    case "needs_review":
      return value;
    default:
      return "unknown";
  }
}

export function decisionLabel(value: string | null | undefined): string {
  switch (normalizeDecision(value)) {
    case "allowed":
      return "Allowed";
    case "blocked":
      return "Blocked";
    case "needs_review":
      return "Needs review";
    case "pending":
      return "Pending";
    case "unknown":
      return "Unknown decision";
  }
}

export function decisionTone(value: string | null | undefined): DecisionTone {
  switch (normalizeDecision(value)) {
    case "allowed":
      return "positive";
    case "blocked":
      return "critical";
    case "needs_review":
      return "warning";
    case "pending":
    case "unknown":
      return "neutral";
  }
}

export function decisionDescription(value: string | null | undefined): string {
  switch (normalizeDecision(value)) {
    case "allowed":
      return "All configured release gates passed.";
    case "blocked":
      return "A critical or mandatory release gate failed.";
    case "needs_review":
      return "Human review is required; this is not a pass.";
    case "pending":
      return "The run is incomplete; pending is not a pass.";
    case "unknown":
      return "The decision was not recognized; treat it as not allowed.";
  }
}

export function isAllowed(value: string | null | undefined): boolean {
  return normalizeDecision(value) === "allowed";
}
