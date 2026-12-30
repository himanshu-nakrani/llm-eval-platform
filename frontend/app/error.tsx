"use client";

import { ErrorNotice } from "@/components/ui";

export default function ErrorBoundary({
  error,
  reset,
}: {
  error: Error & { digest?: string };
  reset: () => void;
}) {
  return (
    <div className="page-section">
      <ErrorNotice error={error} title="The workbench could not render this page" />
      {error.digest ? <p className="muted">Render diagnostic: <code>{error.digest}</code></p> : null}
      <button className="button button-secondary" type="button" onClick={reset}>Try again</button>
    </div>
  );
}
