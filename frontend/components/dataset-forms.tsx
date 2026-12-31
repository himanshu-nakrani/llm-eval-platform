"use client";

import { useActionState, useEffect, useState } from "react";

import {
  createDatasetAction,
  createFixtureAction,
  createRevisionAction,
  loadDatasetRevisionAction,
} from "@/lib/actions";
import type { CaseInput, DatasetRevision } from "@/lib/types";
import { initialActionState, useRefreshOnSuccess } from "@/components/form-shared";
import { ActionFeedback } from "@/components/ui";

export function CreateDatasetForm() {
  const [state, formAction, pending] = useActionState(
    createDatasetAction,
    initialActionState,
  );
  useRefreshOnSuccess(state);

  return (
    <section className="panel form-panel" aria-labelledby="create-dataset-title">
      <h2 id="create-dataset-title">Create a dataset</h2>
      <p className="muted">The first revision is created by submitting its cases.</p>
      <form action={formAction} className="form-stack" aria-busy={pending}>
        <div className="field">
          <label htmlFor="dataset-id">Dataset ID</label>
          <input id="dataset-id" name="id" required maxLength={128} autoComplete="off" />
        </div>
        <div className="field">
          <label htmlFor="dataset-name">Name</label>
          <input id="dataset-name" name="name" required maxLength={200} />
        </div>
        <button className="button button-primary" type="submit" disabled={pending}>
          {pending ? "Creating…" : "Create dataset"}
        </button>
        <ActionFeedback state={state} />
      </form>
    </section>
  );
}

export function FixtureForm() {
  const [state, formAction, pending] = useActionState(
    createFixtureAction,
    initialActionState,
  );

  return (
    <details className="panel form-panel">
      <summary>Create an approved, redacted fixture</summary>
      <form action={formAction} className="form-stack section-space" aria-busy={pending}>
        <div className="field">
          <label htmlFor="fixture-content">Fixture content (JSON object)</label>
          <textarea
            id="fixture-content"
            name="content"
            defaultValue="{}"
            required
            rows={7}
            spellCheck={false}
            className="code-input"
          />
        </div>
        <input type="hidden" name="redaction_state" value="redacted" />
        <label className="checkbox-field">
          <input type="checkbox" name="payload_approved" value="true" required />
          <span>I confirm this content is redacted and approved for fixture storage.</span>
        </label>
        <button className="button button-secondary" type="submit" disabled={pending}>
          {pending ? "Creating fixture…" : "Create fixture"}
        </button>
        <ActionFeedback state={state} />
      </form>
    </details>
  );
}

interface CaseDraft {
  id: string;
  category: string;
  inputText: string;
  expectedText: string;
  permittedRefsText: string;
  fixtureRef: string;
  sourceTraceId: string;
  payloadApproved: boolean;
  mandatory: boolean;
}

function blankDraft(): CaseDraft {
  return {
    id: "",
    category: "",
    inputText: "{}",
    expectedText: "{}",
    permittedRefsText: "",
    fixtureRef: "",
    sourceTraceId: "",
    payloadApproved: false,
    mandatory: false,
  };
}

function draftFromCase(value: CaseInput): CaseDraft {
  return {
    id: value.id,
    category: value.category,
    inputText: JSON.stringify(value.input, null, 2),
    expectedText: JSON.stringify(value.expected, null, 2),
    permittedRefsText: value.permitted_refs.join("\n"),
    fixtureRef: value.fixture_ref ?? "",
    sourceTraceId: value.source_trace_id ?? "",
    payloadApproved: value.payload_approved,
    mandatory: value.mandatory,
  };
}

export function RevisionEditor({
  datasetId,
  currentRevision,
  revisions,
  cases,
}: {
  datasetId: string;
  currentRevision: number;
  revisions: DatasetRevision[];
  cases: CaseInput[];
}) {
  const nestedCurrentCases = revisions.find((item) => item.revision === currentRevision)?.cases;
  const initialCases = nestedCurrentCases ?? cases.filter((item) =>
    !("revision" in item) || item.revision === undefined || item.revision === currentRevision
  );
  const [selectedRevision, setSelectedRevision] = useState(currentRevision);
  const [drafts, setDrafts] = useState<CaseDraft[]>(() =>
    initialCases.length > 0 ? initialCases.map(draftFromCase) : [blankDraft()],
  );
  const [dirty, setDirty] = useState(false);
  const [loadMessage, setLoadMessage] = useState<string>();
  const [loadFailed, setLoadFailed] = useState(false);
  const [loadPending, setLoadPending] = useState(false);
  const [state, formAction, pending] = useActionState(
    createRevisionAction,
    initialActionState,
  );
  useRefreshOnSuccess(state);
  useEffect(() => {
    if (state.status === "success") {
      setDirty(false);
    }
  }, [state]);

  function updateDraft<K extends keyof CaseDraft>(
    index: number,
    field: K,
    value: CaseDraft[K],
  ) {
    setDirty(true);
    setDrafts((current) =>
      current.map((draft, draftIndex) =>
        draftIndex === index ? { ...draft, [field]: value } : draft,
      ),
    );
  }

  async function loadRevision() {
    if (dirty && !window.confirm(
      `Replace unsaved case drafts with revision ${selectedRevision}? Your current edits will be lost.`,
    )) {
      return;
    }
    setLoadPending(true);
    setLoadFailed(false);
    setLoadMessage(undefined);
    try {
      const loaded = await loadDatasetRevisionAction(datasetId, selectedRevision);
      if (loaded.status === "success" && loaded.cases && loaded.cases.length > 0) {
        setDrafts(loaded.cases.map(draftFromCase));
        setDirty(false);
        setLoadMessage(loaded.message);
      } else {
        setLoadFailed(true);
        setLoadMessage(
          loaded.message ?? "The historical revision could not be loaded. Current drafts were preserved.",
        );
      }
    } catch {
      setLoadFailed(true);
      setLoadMessage("The historical revision could not be loaded. Current drafts were preserved.");
    } finally {
      setLoadPending(false);
    }
  }

  return (
    <section className="panel revision-editor" aria-labelledby="revision-editor-title">
      <div className="section-heading">
        <div>
          <h2 id="revision-editor-title">Create the next immutable revision</h2>
          <p className="muted">
            Loading a revision makes an editable copy. Saving always appends a revision; existing manifests never change.
          </p>
        </div>
      </div>

      {dirty ? (
        <p className="notice notice-warning">
          <strong>Unsaved case changes.</strong> Loading a revision will ask before replacing them.
        </p>
      ) : null}

      {revisions.length > 0 ? (
        <div className="revision-loader">
          <div className="field">
            <label htmlFor="base-revision">Revision to copy</label>
            <select
              id="base-revision"
              value={selectedRevision}
              disabled={pending || loadPending}
              onChange={(event) => setSelectedRevision(Number(event.target.value))}
            >
              {revisions.map((revision) => (
                <option key={revision.revision} value={revision.revision}>
                  Revision {revision.revision} · {revision.manifest_hash}
                </option>
              ))}
            </select>
          </div>
          <button className="button button-secondary" type="button" onClick={loadRevision} disabled={pending || loadPending}>
            {loadPending ? "Loading revision…" : "Load as editable copy"}
          </button>
        </div>
      ) : null}
      {loadMessage ? (
        <p
          className={`notice ${loadFailed ? "notice-error" : "notice-info"}`}
          role={loadFailed ? "alert" : "status"}
        >
          {loadMessage}
        </p>
      ) : null}

      <form action={formAction} className="form-stack" aria-busy={pending || loadPending}>
        <input type="hidden" name="dataset_id" value={datasetId} />
        <input type="hidden" name="case_count" value={drafts.length} />
        {drafts.map((draft, index) => {
          const prefix = `cases.${index}`;
          const idPrefix = `case-${index}`;
          return (
            <fieldset className="case-editor" key={idPrefix} disabled={pending || loadPending}>
              <legend>Case {index + 1}</legend>
              <div className="form-grid two-columns">
                <div className="field">
                  <label htmlFor={`${idPrefix}-id`}>Case ID</label>
                  <input
                    id={`${idPrefix}-id`}
                    name={`${prefix}.id`}
                    value={draft.id}
                    onChange={(event) => updateDraft(index, "id", event.target.value)}
                    required
                  />
                </div>
                <div className="field">
                  <label htmlFor={`${idPrefix}-category`}>Category</label>
                  <input
                    id={`${idPrefix}-category`}
                    name={`${prefix}.category`}
                    value={draft.category}
                    onChange={(event) => updateDraft(index, "category", event.target.value)}
                    required
                  />
                </div>
              </div>
              <div className="form-grid two-columns">
                <div className="field">
                  <label htmlFor={`${idPrefix}-input`}>Input (JSON object)</label>
                  <textarea
                    id={`${idPrefix}-input`}
                    name={`${prefix}.input`}
                    className="code-input"
                    rows={8}
                    spellCheck={false}
                    value={draft.inputText}
                    onChange={(event) => updateDraft(index, "inputText", event.target.value)}
                    required
                  />
                </div>
                <div className="field">
                  <label htmlFor={`${idPrefix}-expected`}>Expected behavior (JSON object)</label>
                  <textarea
                    id={`${idPrefix}-expected`}
                    name={`${prefix}.expected`}
                    className="code-input"
                    rows={8}
                    spellCheck={false}
                    value={draft.expectedText}
                    onChange={(event) => updateDraft(index, "expectedText", event.target.value)}
                    required
                    aria-describedby={`${idPrefix}-expected-help`}
                  />
                  <small id={`${idPrefix}-expected-help`}>
                    Supports required/forbidden refs, allowed and expected tools, abstention, latency/cost caps, and output schema.
                  </small>
                </div>
              </div>
              <div className="field">
                <label htmlFor={`${idPrefix}-refs`}>Permitted references (one per line)</label>
                <textarea
                  id={`${idPrefix}-refs`}
                  name={`${prefix}.permitted_refs`}
                  rows={3}
                  value={draft.permittedRefsText}
                  onChange={(event) => updateDraft(index, "permittedRefsText", event.target.value)}
                />
              </div>
              <div className="form-grid two-columns">
                <div className="field">
                  <label htmlFor={`${idPrefix}-fixture`}>Fixture reference (optional)</label>
                  <input
                    id={`${idPrefix}-fixture`}
                    name={`${prefix}.fixture_ref`}
                    value={draft.fixtureRef}
                    onChange={(event) => updateDraft(index, "fixtureRef", event.target.value)}
                    placeholder="sha256:…"
                  />
                </div>
                <div className="field">
                  <label htmlFor={`${idPrefix}-trace`}>Source trace ID (optional)</label>
                  <input
                    id={`${idPrefix}-trace`}
                    name={`${prefix}.source_trace_id`}
                    value={draft.sourceTraceId}
                    onChange={(event) => updateDraft(index, "sourceTraceId", event.target.value)}
                  />
                </div>
              </div>
              <input type="hidden" name={`${prefix}.redaction_state`} value="redacted" />
              <div className="checkbox-row">
                <label className="checkbox-field">
                  <input
                    type="checkbox"
                    name={`${prefix}.payload_approved`}
                    value="true"
                    checked={draft.payloadApproved}
                    onChange={(event) => updateDraft(index, "payloadApproved", event.target.checked)}
                    required
                  />
                  <span>Payload is redacted and approved for this case.</span>
                </label>
                <label className="checkbox-field">
                  <input
                    type="checkbox"
                    name={`${prefix}.mandatory`}
                    value="true"
                    checked={draft.mandatory}
                    onChange={(event) => updateDraft(index, "mandatory", event.target.checked)}
                  />
                  <span>Mandatory release-gate case</span>
                </label>
              </div>
              <button
                className="button button-quiet"
                type="button"
                onClick={() => {
                  setDirty(true);
                  setDrafts((current) => current.filter((_, draftIndex) => draftIndex !== index));
                }}
                disabled={pending || loadPending || drafts.length === 1}
              >
                Remove case {index + 1}
              </button>
            </fieldset>
          );
        })}
        <div className="button-row">
          <button
            className="button button-secondary"
            type="button"
            disabled={pending || loadPending}
            onClick={() => {
              setDirty(true);
              setDrafts((current) => [...current, blankDraft()]);
            }}
          >
            Add another case
          </button>
          <button className="button button-primary" type="submit" disabled={pending || loadPending}>
            {pending ? "Creating revision…" : "Create immutable revision"}
          </button>
        </div>
        <ActionFeedback state={state} />
      </form>
    </section>
  );
}
