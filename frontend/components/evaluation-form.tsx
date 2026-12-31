"use client";

import { useActionState, useState } from "react";

import { createEvaluationAction } from "@/lib/actions";
import type { Dataset } from "@/lib/types";
import { initialActionState, useRefreshOnSuccess } from "@/components/form-shared";
import { ActionFeedback, EmptyState } from "@/components/ui";

const adapterTemplate = JSON.stringify({ type: "fixture", ref: "" }, null, 2);

function ArmFields({ prefix, title }: { prefix: "baseline" | "candidate"; title: string }) {
  return (
    <fieldset className="form-section">
      <legend>{title} arm pin</legend>
      <div className="form-grid two-columns">
        <div className="field">
          <label htmlFor={`${prefix}-app`}>App revision</label>
          <input id={`${prefix}-app`} name={`${prefix}.app_revision`} required autoComplete="off" />
        </div>
        <div className="field">
          <label htmlFor={`${prefix}-prompt`}>Prompt revision</label>
          <input id={`${prefix}-prompt`} name={`${prefix}.prompt_revision`} required autoComplete="off" />
        </div>
        <div className="field">
          <label htmlFor={`${prefix}-model`}>Model</label>
          <input id={`${prefix}-model`} name={`${prefix}.model`} required autoComplete="off" />
        </div>
        <div className="field">
          <label htmlFor={`${prefix}-provider`}>Provider revision</label>
          <input id={`${prefix}-provider`} name={`${prefix}.provider_revision`} required autoComplete="off" />
        </div>
      </div>
      <div className="field">
        <label htmlFor={`${prefix}-tools`}>Tool fixtures (JSON object, optional)</label>
        <textarea
          id={`${prefix}-tools`}
          name={`${prefix}.tool_fixtures`}
          className="code-input"
          defaultValue="{}"
          rows={5}
          spellCheck={false}
          aria-describedby={`${prefix}-tools-help`}
        />
        <small id={`${prefix}-tools-help`}>
          Map tool names to existing sha256: references with exactly 64 lowercase hexadecimal characters. Inline content and nested values are rejected; an empty {"{}"} object is valid.
        </small>
      </div>
      <div className="field">
        <label htmlFor={`${prefix}-adapter`}>Arm adapter JSON</label>
        <textarea
          id={`${prefix}-adapter`}
          name={`${prefix}.adapter`}
          className="code-input"
          defaultValue={adapterTemplate}
          rows={6}
          spellCheck={false}
          required
          aria-describedby={`${prefix}-adapter-help`}
        />
        <small id={`${prefix}-adapter-help`}>
          Use {"{\"type\":\"fixture\",\"ref\":\"sha256:…\"}"} or {"{\"type\":\"http\",\"url\":\"https://…\"}"}. HTTP URLs must not include username or password credentials.           The selected adapter is frozen into this run.
        </small>
      </div>
      <div className="field">
        <label className="checkbox-field" htmlFor={`${prefix}-payload-approval`}>
          <input
            id={`${prefix}-payload-approval`}
            type="checkbox"
            name={`${prefix}.payload_approval`}
            value="true"
            aria-describedby={`${prefix}-payload-approval-help`}
          />
          <span>Approve redacted HTTP payload capture for model grading</span>
        </label>
        <small id={`${prefix}-payload-approval-help`}>
          For HTTP adapters, checked approval allows sanitized outputs to be stored as governed seven-day fixtures and sent to the model grader. Without it, raw HTTP output is neither persisted nor sent to the model grader, and nuance checks become needs_review / governed_output_required. Fixture-adapter outputs are already governed and need no additional approval.
        </small>
      </div>
    </fieldset>
  );
}

export function EvaluationForm({ datasets }: { datasets: Dataset[] }) {
  const firstDataset = datasets[0];
  const [datasetId, setDatasetId] = useState(firstDataset?.id ?? "");
  const [revision, setRevision] = useState(
    firstDataset ? String(firstDataset.current_revision) : "",
  );
  const [state, formAction, pending] = useActionState(
    createEvaluationAction,
    initialActionState,
  );
  useRefreshOnSuccess(state);

  if (!firstDataset) {
    return (
      <EmptyState title="A dataset is required" href="/datasets" actionLabel="Create or open a dataset">
        No dataset is available to pin. Submit a dataset revision before creating an evaluation.
      </EmptyState>
    );
  }

  function selectDataset(nextId: string) {
    setDatasetId(nextId);
    const selected = datasets.find((dataset) => dataset.id === nextId);
    setRevision(selected ? String(selected.current_revision) : "");
  }

  return (
    <section className="panel form-panel" aria-labelledby="evaluation-form-title">
      <h2 id="evaluation-form-title">Submit a frozen paired run</h2>
      <p className="muted">
        Both arms execute the same dataset revision. Every model, prompt, provider, adapter, grader, and gate pin is recorded before queueing.
      </p>
      <form action={formAction} className="form-stack" aria-busy={pending}>
        <fieldset className="form-section">
          <legend>Dataset and grading pins</legend>
          <div className="form-grid two-columns">
            <div className="field">
              <label htmlFor="evaluation-dataset">Dataset</label>
              <select
                id="evaluation-dataset"
                name="dataset.id"
                value={datasetId}
                onChange={(event) => selectDataset(event.target.value)}
                required
              >
                {datasets.map((dataset) => (
                  <option key={dataset.id} value={dataset.id}>{dataset.name} · {dataset.id}</option>
                ))}
              </select>
            </div>
            <div className="field">
              <label htmlFor="evaluation-revision">Dataset revision</label>
              <input
                id="evaluation-revision"
                name="dataset.revision"
                type="number"
                min={1}
                step={1}
                value={revision}
                onChange={(event) => setRevision(event.target.value)}
                required
              />
            </div>
            <div className="field">
              <label htmlFor="rubric-revision">Rubric revision</label>
              <input id="rubric-revision" name="rubric_revision" type="number" min={1} step={1} required />
            </div>
            <div className="field">
              <label htmlFor="grader-revision">Grader revision</label>
              <input id="grader-revision" name="grader_revision" required autoComplete="off" />
            </div>
          </div>
        </fieldset>

        <ArmFields prefix="baseline" title="Baseline" />
        <ArmFields prefix="candidate" title="Candidate" />

        <fieldset className="form-section">
          <legend>Release gate</legend>
          <div className="form-grid two-columns">
            <div className="field">
              <label htmlFor="policy-revision">Gate policy revision</label>
              <input id="policy-revision" name="gate.policy_revision" type="number" min={1} step={1} required />
            </div>
            <div className="field">
              <label htmlFor="tolerance-points">Non-inferiority tolerance (percentage points)</label>
              <input
                id="tolerance-points"
                name="gate.tolerance_points"
                type="number"
                min={0}
                step="any"
                required
                aria-describedby="tolerance-help"
              />
              <small id="tolerance-help">The bootstrap lower bound must not fall below the negative of this value.</small>
            </div>
          </div>
          <div className="field">
            <label htmlFor="mandatory-categories">Mandatory categories (comma or newline separated)</label>
            <textarea
              id="mandatory-categories"
              name="gate.mandatory_categories"
              rows={3}
              aria-describedby="mandatory-help"
            />
            <small id="mandatory-help">Missing mandatory cases or incomplete denominators cannot produce an allow decision.</small>
          </div>
        </fieldset>

        <button className="button button-primary" type="submit" disabled={pending}>
          {pending ? "Queueing frozen run…" : "Queue paired evaluation"}
        </button>
        <ActionFeedback state={state} />
      </form>
    </section>
  );
}
