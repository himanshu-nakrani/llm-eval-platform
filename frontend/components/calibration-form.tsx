"use client";

import { useActionState } from "react";

import { lookupLatestCalibrationAction } from "@/lib/actions";
import { CALIBRATION_EVIDENCE_REQUIRED } from "@/lib/calibration-constants";
import { initialActionState } from "@/components/form-shared";
import { ActionFeedback } from "@/components/ui";

export function CalibrationEvidenceNotice() {
  return (
    <section className="panel" aria-labelledby="calibration-evidence-title">
      <div className="section-heading">
        <div>
          <p className="eyebrow">Read-only historical evidence</p>
          <h2 id="calibration-evidence-title">Evidence-backed calibration collection is not enabled</h2>
        </div>
      </div>
      <p className="notice notice-info">
        Bare-label calibration creation was removed. New reports require an evidence-backed collection workflow that is not enabled.
      </p>
      <p className="text-warning">
        Automated nuance approval is disabled. Reason: <code>{CALIBRATION_EVIDENCE_REQUIRED}</code>. Historical reports are read-only and remain available by exact pinned lookup; nuance checks route to humans while deterministic checks still gate.
      </p>
    </section>
  );
}

export function LatestCalibrationLookup() {
  const [state, formAction, pending] = useActionState(
    lookupLatestCalibrationAction,
    initialActionState,
  );

  return (
    <section className="panel form-panel" aria-labelledby="calibration-lookup-title">
      <div>
        <h2 id="calibration-lookup-title">Find the latest pinned report</h2>
        <p className="muted">All four grader, rubric, and prompt-pair pins must match exactly. A missing report is never treated as approval. Reports are read-only.</p>
      </div>
      <form action={formAction} className="form-stack" aria-busy={pending}>
        <div className="field">
          <label htmlFor="lookup-grader-revision">Grader revision</label>
          <input
            id="lookup-grader-revision"
            name="grader_revision"
            required
            minLength={1}
            maxLength={128}
            autoComplete="off"
            disabled={pending}
          />
        </div>
        <div className="field">
          <label htmlFor="lookup-rubric-revision">Rubric revision</label>
          <input
            id="lookup-rubric-revision"
            name="rubric_revision"
            type="number"
            min={0}
            step={1}
            required
            disabled={pending}
          />
        </div>
        <div className="form-grid two-columns">
          <div className="field">
            <label htmlFor="lookup-baseline-prompt-revision">Baseline prompt revision</label>
            <input
              id="lookup-baseline-prompt-revision"
              name="baseline_prompt_revision"
              required
              minLength={1}
              maxLength={128}
              autoComplete="off"
              disabled={pending}
            />
          </div>
          <div className="field">
            <label htmlFor="lookup-candidate-prompt-revision">Candidate prompt revision</label>
            <input
              id="lookup-candidate-prompt-revision"
              name="candidate_prompt_revision"
              required
              minLength={1}
              maxLength={128}
              autoComplete="off"
              disabled={pending}
            />
          </div>
        </div>
        <button className="button button-secondary" type="submit" disabled={pending}>
          {pending ? "Looking up calibration…" : "Find latest calibration"}
        </button>
        <ActionFeedback state={state} />
      </form>
    </section>
  );
}
