import Link from "next/link";
import type { ReactNode } from "react";

import { toApiError } from "@/lib/errors";
import type { ActionState } from "@/lib/types";

export function PageHeader({
  eyebrow,
  title,
  description,
  actions,
}: {
  eyebrow?: string;
  title: string;
  description?: string;
  actions?: ReactNode;
}) {
  return (
    <header className="page-header">
      <div>
        {eyebrow ? <p className="eyebrow">{eyebrow}</p> : null}
        <h1>{title}</h1>
        {description ? <p className="page-description">{description}</p> : null}
      </div>
      {actions ? <div className="page-actions">{actions}</div> : null}
    </header>
  );
}

export function Badge({
  children,
  tone = "neutral",
}: {
  children: ReactNode;
  tone?: "neutral" | "positive" | "critical" | "warning" | "info";
}) {
  return <span className={`badge badge-${tone}`}>{children}</span>;
}
export function StateBadge({ state }: { state: string }) {
  const normalized = state.toLowerCase();
  const tone =
    normalized === "complete" || normalized === "allowed"
      ? "positive"
      : normalized === "partial" || normalized === "needs_review"
        ? "warning"
        : normalized === "failed" || normalized === "blocked"
          ? "critical"
          : normalized === "running" || normalized === "open"
            ? "info"
            : "neutral";
  return <Badge tone={tone}>{state.replaceAll("_", " ")}</Badge>;
}

export function ErrorNotice({
  error,
  title = "Request failed",
}: {
  error: unknown;
  title?: string;
}) {
  const apiError = toApiError(error);
  return (
    <section className="notice notice-error" role="alert" aria-live="assertive">
      <h2>{title}</h2>
      <p>{apiError.message}</p>
      <dl className="error-metadata">
        {apiError.status > 0 ? (
          <div><dt>Status</dt><dd>{apiError.status}</dd></div>
        ) : null}
        <div><dt>Code</dt><dd><code>{apiError.code}</code></dd></div>
        {apiError.correlationId ? (
          <div>
            <dt>Correlation ID</dt>
            <dd><code>{apiError.correlationId}</code></dd>
          </div>
        ) : null}
      </dl>
    </section>
  );
}

export function EmptyState({
  title,
  children,
  href,
  actionLabel,
}: {
  title: string;
  children: ReactNode;
  href?: string;
  actionLabel?: string;
}) {
  return (
    <section className="empty-state">
      <h2>{title}</h2>
      <p>{children}</p>
      {href && actionLabel ? <Link className="button button-secondary" href={href}>{actionLabel}</Link> : null}
    </section>
  );
}

export function ActionFeedback({ state }: { state: ActionState }) {
  const feedback = state.status === "idle" ? null : (
    <div className={`notice action-feedback ${state.status === "success" ? "notice-success" : "notice-error"}`}>
      <p>{state.message}</p>
      {state.correlationId ? (
        <p>Correlation ID: <code>{state.correlationId}</code></p>
      ) : null}
      {state.href ? <Link className="text-link" href={state.href}>Open the saved record</Link> : null}
    </div>
  );
  return (
    <div className="action-feedback-regions">
      <div aria-live="polite" aria-atomic="true">{state.status === "success" ? feedback : null}</div>
      <div aria-live="assertive" aria-atomic="true">{state.status === "error" ? feedback : null}</div>
    </div>
  );
}

export function JsonBlock({ value, label }: { value: unknown; label?: string }) {
  if (value === undefined) {
    return <p className="muted">Not reported.</p>;
  }
  return (
    <div className="json-block">
      {label ? <h3>{label}</h3> : null}
      <pre tabIndex={0} role="region" aria-label={label ?? "JSON evidence"}>{JSON.stringify(value, null, 2)}</pre>
    </div>
  );
}
