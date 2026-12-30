"use client";

import { useActionState, useState } from "react";
import type { ChangeEvent, FormEvent } from "react";

import {
  createCalibrationAction,
  lookupLatestCalibrationAction,
} from "@/lib/actions";
import {
  CalibrationValidationError,
  parseCalibrationRequest,
} from "@/components/calibration-validation";
import { initialActionState } from "@/components/form-shared";
import { ActionFeedback } from "@/components/ui";

export function CalibrationForm() {
  const [examplesText, setExamplesText] = useState("");
  const [localError, setLocalError] = useState<string | null>(null);
  const [loadMessage, setLoadMessage] = useState<string | null>(null);
  const [state, formAction, pending] = useActionState(
    createCalibrationAction,
    initialActionState,
  );

  function validateSubmission(event: FormEvent<HTMLFormElement>) {
    const data = new FormData(event.currentTarget);
    const rubricText = String(data.get("rubric_revision") ?? "").trim();
    if (!rubricText) {
      event.preventDefault();
      setLocalError("Rubric revision is required.");
      return;
    }

    try {
      parseCalibrationRequest(
        String(data.get("grader_revision") ?? ""),
        Number(rubricText),
        String(data.get("examples") ?? ""),
      );
      setLocalError(null);
    } catch (error) {
      event.preventDefault();
      setLocalError(
        error instanceof CalibrationValidationError
          ? error.message
          : "Calibration input is invalid. Raw example content is not included in errors.",
      );
    }
  }

  async function loadJsonFile(event: ChangeEvent<HTMLInputElement>) {
    const file = event.target.files?.[0];
    if (!file) {
      return;
    }
    try {
      const text = await file.text();
      setExamplesText(text);
      setLocalError(null);
      setLoadMessage(
        "JSON file loaded as editable text. Review and validate all 100 examples before submitting; loading does not persist them.",
      );
    } catch {
      setLoadMessage(null);
      setLocalError("The selected JSON file could not be read.");
    }
  }

  function formatJson() {
    try {
      const parsed: unknown = JSON.parse(examplesText);
      setExamplesText(JSON.stringify(parsed, null, 2));
      setLocalError(null);
      setLoadMessage("JSON formatting applied. No examples have been submitted or persisted.");
    } catch {
      setLoadMessage(null);
      setLocalError("Examples must be valid JSON before formatting. Raw content is not included in errors.");
    }
  }

  return (
    <section className="panel form-panel" aria-labelledby="calibration-form-title">
      <div>
        <h2 id="calibration-form-title">Create a pinned calibration</h2>
        <p className="muted">
          Submit exactly 100 double-reviewed examples. The API assigns 80 to calibration and 20 to held-out, then persists the computed report.
        </p>
      </div>
      <form action={formAction} onSubmit={validateSubmission} className="form-stack" aria-busy={pending}>
        <div className="form-grid two-columns">
          <div className="field">
            <label htmlFor="calibration-grader-revision">Grader revision</label>
            <input
              id="calibration-grader-revision"
              name="grader_revision"
              required
              minLength={1}
              maxLength={128}
              autoComplete="off"
              disabled={pending}
            />
          </div>
          <div className="field">
            <label htmlFor="calibration-rubric-revision">Rubric revision</label>
            <input
              id="calibration-rubric-revision"
              name="rubric_revision"
              type="number"
              min={0}
              step={1}
              required
              disabled={pending}
            />
          </div>
        </div>

        <div className="field">
          <label htmlFor="calibration-example-file">Load examples from a JSON file</label>
          <input
            id="calibration-example-file"
            type="file"
            accept="application/json,.json"
            onChange={loadJsonFile}
            disabled={pending}
          />
          <small>The file is read locally into the editor below; it is not uploaded until you submit the form.</small>
        </div>

        <div className="field">
          <label htmlFor="calibration-examples">Examples (JSON array)</label>
          <textarea
            id="calibration-examples"
            name="examples"
            className="code-input"
            rows={20}
            required
            spellCheck={false}
            value={examplesText}
            onChange={(event) => {
              setExamplesText(event.target.value);
              setLocalError(null);
              setLoadMessage(null);
            }}
            aria-invalid={Boolean(localError)}
            aria-describedby={`calibration-examples-help${localError ? " calibration-examples-error" : ""}`}
            disabled={pending}
          />
          <small id="calibration-examples-help">
            Each of the exactly 100 objects must contain only id, category, expected, and predicted. IDs must be unique; IDs and categories are 1–128 characters; outcomes are pass or fail. No example template or result is prefilled.
          </small>
        </div>

        {localError ? (
          <p id="calibration-examples-error" className="notice notice-error" role="alert">{localError}</p>
        ) : null}
        {loadMessage ? <p className="notice notice-info" role="status">{loadMessage}</p> : null}

        <div className="button-row">
          <button className="button button-secondary" type="button" onClick={formatJson} disabled={pending}>
            Format JSON
          </button>
          <button className="button button-primary" type="submit" disabled={pending}>
            {pending ? "Persisting calibration…" : "Create calibration report"}
          </button>
        </div>
        <ActionFeedback state={state} />
      </form>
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
        <p className="muted">Both pins must match exactly. A missing report is never treated as approval.</p>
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
        <button className="button button-secondary" type="submit" disabled={pending}>
          {pending ? "Looking up calibration…" : "Find latest calibration"}
        </button>
        <ActionFeedback state={state} />
      </form>
    </section>
  );
}
