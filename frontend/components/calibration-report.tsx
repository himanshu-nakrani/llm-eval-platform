import { Badge } from "@/components/ui";
import { formatDateTime, formatNumber, formatPercent } from "@/lib/format";
import type {
  Calibration,
  CalibrationConfusionMatrix,
  CalibrationOutcome,
} from "@/lib/types";

export function AutomatedQualityNotice({ reason }: { reason: string }) {
  return (
    <section
      className="notice notice-error"
      aria-labelledby="automated-quality-title"
      data-automated-quality="disabled"
      data-automated-quality-reason={reason}
    >
      <div className="section-heading">
        <div>
          <p className="eyebrow">EV-08 kill switch</p>
          <h2 id="automated-quality-title">Automated quality approval disabled</h2>
        </div>
        <Badge tone="critical">Disabled</Badge>
      </div>
      <p className="text-warning">
        Historical reports are read-only. Automated nuance approval is disabled because evidence-backed calibration collection is not enabled. Reason: <code>{reason}</code>.
      </p>
      <p className="muted">
        Raw held-out agreement and legacy API approval flags are historical metrics only; they cannot enable automated approval. Nuance checks route to humans while deterministic checks still gate every release.
      </p>
    </section>
  );
}

export interface ConfusionMatrixRow {
  expected: CalibrationOutcome;
  predictedPass: number;
  predictedFail: number;
}

export function confusionMatrixRows(
  matrix: CalibrationConfusionMatrix,
): ConfusionMatrixRow[] {
  return [
    {
      expected: "pass",
      predictedPass: matrix.expected_pass.predicted_pass,
      predictedFail: matrix.expected_pass.predicted_fail,
    },
    {
      expected: "fail",
      predictedPass: matrix.expected_fail.predicted_pass,
      predictedFail: matrix.expected_fail.predicted_fail,
    },
  ];
}

export function ConfusionMatrix({
  matrix,
}: {
  matrix: CalibrationConfusionMatrix;
}) {
  const rows = confusionMatrixRows(matrix);
  return (
    <div className="table-scroll" role="region" tabIndex={0} aria-label="Scrollable calibration confusion matrix">
      <table className="metric-table">
        <caption>Rows are expected outcomes; columns are grader predictions.</caption>
        <thead>
          <tr>
            <th scope="col">Expected outcome</th>
            <th scope="col">Predicted pass</th>
            <th scope="col">Predicted fail</th>
          </tr>
        </thead>
        <tbody>
          {rows.map((row) => (
            <tr key={row.expected} data-expected={row.expected}>
              <th scope="row">Expected {row.expected}</th>
              <td>{formatNumber(row.predictedPass)}</td>
              <td>{formatNumber(row.predictedFail)}</td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}

export function CalibrationReport({ calibration }: { calibration: Calibration }) {
  const { metrics } = calibration;
  const baselinePromptRevision = calibration.baseline_prompt_revision;
  const candidatePromptRevision = calibration.candidate_prompt_revision;
  const summaries = [
    {
      label: "Overall agreement",
      agreement: metrics.overall_agreement,
      count: metrics.overall_count,
    },
    {
      label: "Calibration agreement",
      agreement: metrics.calibration_agreement,
      count: metrics.calibration_count,
    },
    {
      label: "Held-out agreement",
      agreement: metrics.held_out_agreement,
      count: metrics.held_out_count,
    },
  ];
  const categories = Object.entries(metrics.per_category).sort(([left], [right]) =>
    left.localeCompare(right),
  );

  return (
    <div className="page-stack">
      <AutomatedQualityNotice reason={calibration.approval_reason} />

      <section aria-labelledby="calibration-pins-title">
        <div className="section-heading">
          <div><p className="eyebrow">Read-only historical evidence</p><h2 id="calibration-pins-title">Persisted calibration identity</h2></div>
        </div>
        <dl className="metadata-grid panel">
          <div><dt>Calibration ID</dt><dd>{calibration.id}</dd></div>
          <div><dt>Grader revision</dt><dd>{calibration.grader_revision}</dd></div>
          <div><dt>Rubric revision</dt><dd>{formatNumber(calibration.rubric_revision)}</dd></div>
          <div><dt>Baseline prompt revision</dt><dd className={baselinePromptRevision === null ? "text-warning" : undefined}>{baselinePromptRevision === null ? "Missing (legacy)" : <code className="legacy-pin">{baselinePromptRevision}</code>}</dd></div>
          <div><dt>Candidate prompt revision</dt><dd className={candidatePromptRevision === null ? "text-warning" : undefined}>{candidatePromptRevision === null ? "Missing (legacy)" : <code className="legacy-pin">{candidatePromptRevision}</code>}</dd></div>
          <div><dt>Sample size</dt><dd>{formatNumber(calibration.sample_size)}</dd></div>
          <div><dt>Created by</dt><dd>{calibration.created_by}</dd></div>
          <div><dt>Created</dt><dd>{formatDateTime(calibration.created_at)}</dd></div>
        </dl>
      </section>

      <section aria-labelledby="agreement-summary-title">
        <div className="section-heading">
          <div><p className="eyebrow">Raw API metrics</p><h2 id="agreement-summary-title">Agreement and denominators</h2></div>
        </div>
        <dl className="summary-grid">
          {summaries.map((summary) => (
            <div className="summary-card" key={summary.label}>
              <dt>{summary.label}</dt>
              <dd>{formatPercent(summary.agreement, 2)}</dd>
              <p className="muted">{formatNumber(summary.count)} examples</p>
            </div>
          ))}
        </dl>
      </section>

      <section className="panel" aria-labelledby="confusion-matrix-title">
        <div className="section-heading">
          <div><h2 id="confusion-matrix-title">2×2 confusion matrix</h2><p className="muted">Counts cover the full persisted calibration sample.</p></div>
        </div>
        <ConfusionMatrix matrix={metrics.confusion_matrix} />
      </section>

      <section aria-labelledby="category-agreement-title">
        <div className="section-heading">
          <div><h2 id="category-agreement-title">Per-category agreement</h2><p className="muted">Agreement counts and denominators are reported separately for every category.</p></div>
        </div>
        <div className="table-scroll" role="region" tabIndex={0} aria-label="Scrollable per-category calibration metrics">
          <table className="metric-table">
            <thead><tr><th scope="col">Category</th><th scope="col">Agreement</th><th scope="col">Agreements</th><th scope="col">Count</th></tr></thead>
            <tbody>
              {categories.map(([category, values]) => (
                <tr key={category}>
                  <th scope="row">{category}</th>
                  <td>{formatPercent(values.agreement, 2)}</td>
                  <td>{formatNumber(values.agreements)}</td>
                  <td>{formatNumber(values.count)}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      </section>

      <section aria-labelledby="split-membership-title">
        <div className="section-heading">
          <div><h2 id="split-membership-title">Split membership</h2><p className="muted">Expand either split to inspect the exact example IDs assigned by the API.</p></div>
        </div>
        <div className="form-grid two-columns">
          <details className="panel">
            <summary>Calibration split · {formatNumber(metrics.calibration_count)} examples</summary>
            <ol className="section-space">
              {metrics.split_ids.calibration.map((id) => <li key={id}><code>{id}</code></li>)}
            </ol>
          </details>
          <details className="panel">
            <summary>Held-out split · {formatNumber(metrics.held_out_count)} examples</summary>
            <ol className="section-space">
              {metrics.split_ids.held_out.map((id) => <li key={id}><code>{id}</code></li>)}
            </ol>
          </details>
        </div>
      </section>
    </div>
  );
}
