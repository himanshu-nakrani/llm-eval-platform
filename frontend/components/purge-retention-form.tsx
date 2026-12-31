"use client";

import { useActionState } from "react";

import { initialActionState, useRefreshOnSuccess } from "@/components/form-shared";
import { ActionFeedback } from "@/components/ui";
import { purgeRetentionAction } from "@/lib/retention-actions";

export function PurgeRetentionForm() {
  const [state, formAction, pending] = useActionState(
    purgeRetentionAction,
    initialActionState,
  );
  useRefreshOnSuccess(state);

  return (
    <section className="panel form-panel" aria-labelledby="retention-purge-title">
      <h2 id="retention-purge-title">Purge retention evidence</h2>
      <p className="notice notice-warning">
        Purge permanently removes diagnostic evidence. Dependent runs cannot be replayed, and any stored decision remains immutable.
      </p>
      <p className="muted">
        Enter references only, never fixture content or credentials. Identity, tenant, and authorization are resolved on the server.
      </p>
      <form action={formAction} className="form-stack" aria-busy={pending}>
        <div className="field">
          <label htmlFor="retention-reason">Reason code</label>
          <select
            id="retention-reason"
            name="reason"
            required
            defaultValue="reviewer_request"
            disabled={pending}
            aria-describedby="retention-reason-help"
          >
            <option value="reviewer_request">Reviewer request</option>
            <option value="privacy_incident">Privacy incident</option>
            <option value="legal_erasure">Legal erasure</option>
          </select>
          <small id="retention-reason-help">Fixed audit category; free-text incident details are never stored.</small>
        </div>
        <div className="form-grid two-columns">
          <div className="field">
            <label htmlFor="retention-fixture-refs">Fixture refs (optional)</label>
            <textarea
              id="retention-fixture-refs"
              name="fixture_refs"
              className="code-input"
              rows={5}
              autoComplete="off"
              spellCheck={false}
              disabled={pending}
              aria-describedby="retention-fixture-refs-help"
            />
            <small id="retention-fixture-refs-help">Up to 100 sha256: references, one per line or comma-separated.</small>
          </div>
          <div className="field">
            <label htmlFor="retention-trace-ids">Trace IDs (optional)</label>
            <textarea
              id="retention-trace-ids"
              name="trace_ids"
              className="code-input"
              rows={5}
              autoComplete="off"
              spellCheck={false}
              disabled={pending}
              aria-describedby="retention-trace-ids-help"
            />
            <small id="retention-trace-ids-help">Up to 100 trace IDs, one per line or comma-separated.</small>
          </div>
        </div>
        <button className="button button-primary" type="submit" disabled={pending}>
          {pending ? "Purging retention evidence…" : "Purge retention evidence"}
        </button>
        <ActionFeedback state={state} />
      </form>
    </section>
  );
}
