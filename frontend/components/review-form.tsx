"use client";

import { useActionState, useState } from "react";

import { createReviewAction } from "@/lib/actions";
import { initialActionState, useRefreshOnSuccess } from "@/components/form-shared";
import { ActionFeedback } from "@/components/ui";

export function ReviewForm({
  runIds,
  caseIdsByRun,
  initialRunId = "",
  initialCaseId = "",
}: {
  runIds: string[];
  caseIdsByRun: Record<string, string[]>;
  initialRunId?: string;
  initialCaseId?: string;
}) {
  const [runId, setRunId] = useState(initialRunId);
  const [caseId, setCaseId] = useState(initialCaseId);
  const [state, formAction, pending] = useActionState(
    createReviewAction,
    initialActionState,
  );
  useRefreshOnSuccess(state);

  return (
    <section className="panel form-panel" aria-labelledby="adjudication-form-title">
      <h2 id="adjudication-form-title">Append an adjudication</h2>
      <p className="muted">
        A reason is required. Reviewer identity is resolved by the API; the automated score remains unchanged.
      </p>
      <form action={formAction} className="form-stack" aria-busy={pending}>
        <div className="form-grid two-columns">
          <div className="field">
            <label htmlFor="review-run">Run ID</label>
            <input
              id="review-run"
              name="run_id"
              list="review-run-options"
              value={runId}
              onChange={(event) => {
                setRunId(event.target.value);
                setCaseId("");
              }}
              required
              autoComplete="off"
            />
            <datalist id="review-run-options">
              {runIds.map((id) => <option key={id} value={id} />)}
            </datalist>
          </div>
          <div className="field">
            <label htmlFor="review-case">Case ID</label>
            <input
              id="review-case"
              name="case_id"
              list="review-case-options"
              value={caseId}
              onChange={(event) => setCaseId(event.target.value)}
              required
              autoComplete="off"
            />
            <datalist id="review-case-options">
              {(caseIdsByRun[runId] ?? []).map((id) => <option key={id} value={id} />)}
            </datalist>
          </div>
        </div>
        <div className="field">
          <label htmlFor="adjudicated-value">Adjudicated value</label>
          <select id="adjudicated-value" name="adjudicated_value" defaultValue="" required>
            <option value="" disabled>Select a decision</option>
            <option value="pass">Pass</option>
            <option value="fail">Fail</option>
          </select>
        </div>
        <div className="field">
          <label htmlFor="review-reason">Reason</label>
          <textarea
            id="review-reason"
            name="reason"
            rows={5}
            required
            minLength={1}
            maxLength={5000}
            aria-describedby="review-reason-help"
          />
          <small id="review-reason-help">Explain the evidence and whether the automated outcome should be upheld or overridden.</small>
        </div>
        <button className="button button-primary" type="submit" disabled={pending}>
          {pending ? "Appending review…" : "Append adjudication"}
        </button>
        <ActionFeedback state={state} />
      </form>
    </section>
  );
}
