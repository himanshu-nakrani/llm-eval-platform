import { Badge } from "@/components/ui";
import { formatDateTime, formatNumber, formatPercent } from "@/lib/format";
import type {
  Calibration,
  CalibrationConfusionMatrix,
  CalibrationOutcome,
} from "@/lib/types";

export const AUTOMATED_QUALITY_THRESHOLD = 0.85;

export interface AutomatedQualityState {
  enabled: boolean;
  thresholdMet: boolean;
  apiEnabled: boolean;
}

export function getAutomatedQualityState(
  heldOutAgreement: number | null | undefined,
  apiApproval: boolean | null | undefined,
): AutomatedQualityState {
  const thresholdMet =
    typeof heldOutAgreement === "number" &&
    Number.isFinite(heldOutAgreement) &&
    heldOutAgreement >= AUTOMATED_QUALITY_THRESHOLD;
  const apiEnabled = apiApproval === true;
  return {
    enabled: thresholdMet && apiEnabled,
    thresholdMet,
    apiEnabled,
  };
}

export function AutomatedQualityNotice({
  heldOutAgreement,
  apiApproval,
}: {
  heldOutAgreement: number | null | undefined;
  apiApproval: boolean | null | undefined;
}) {
  const quality = getAutomatedQualityState(heldOutAgreement, apiApproval);
  return (
    <section
      className={`notice ${quality.enabled ? "notice-success" : "notice-error"}`}
      aria-labelledby="automated-quality-title"
      data-automated-quality={quality.enabled ? "enabled" : "disabled"}
    >
      <div className="section-heading">
        <div>
          <p className="eyebrow">EV-08 kill switch</p>
          <h2 id="automated-quality-title">
            Automated quality approval {quality.enabled ? "enabled" : "disabled"}
          </h2>
        </div>
        <Badge tone={quality.enabled ? "positive" : "critical"}>
          {quality.enabled ? "Enabled" : "Disabled"}
        </Badge>
      </div>
      {quality.enabled ? (
        <p>
          Held-out agreement {formatPercent(heldOutAgreement, 2)} meets the 85% minimum and the API approval flag is true. Deterministic checks still gate every release.
        </p>
      ) : !quality.thresholdMet ? (
        <p className="text-warning">
          Held-out agreement {formatPercent(heldOutAgreement, 2)} does not meet the 85% minimum. Automated quality approval is disabled; nuance checks route to humans while deterministic checks still gate.
        </p>
      ) : (
        <p className="text-warning">
          Held-out agreement {formatPercent(heldOutAgreement, 2)} meets the 85% minimum, but the API approval flag is not true. Automated quality approval remains disabled and nuance checks route to humans.
        </p>
      )}
      <p className="muted">
        API automated_quality_approval: <code>{String(apiApproval)}</code> · Held-out agreement: <code>{formatPercent(heldOutAgreement, 2)}</code>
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
    <div className="table-scroll" tabIndex={0} aria-label="Scrollable calibration confusion matrix">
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
      <AutomatedQualityNotice
        heldOutAgreement={calibration.held_out_agreement}
        apiApproval={calibration.automated_quality_approval}
      />

      <section aria-labelledby="calibration-pins-title">
        <div className="section-heading">
          <div><p className="eyebrow">Append-only evidence</p><h2 id="calibration-pins-title">Persisted calibration identity</h2></div>
        </div>
        <dl className="metadata-grid panel">
          <div><dt>Calibration ID</dt><dd>{calibration.id}</dd></div>
          <div><dt>Grader revision</dt><dd>{calibration.grader_revision}</dd></div>
          <div><dt>Rubric revision</dt><dd>{formatNumber(calibration.rubric_revision)}</dd></div>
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
        <div className="table-scroll" tabIndex={0} aria-label="Scrollable per-category calibration metrics">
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
