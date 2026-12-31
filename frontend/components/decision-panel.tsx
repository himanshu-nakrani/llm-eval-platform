import Link from "next/link";

import { DecisionBadge } from "@/components/decision-badge";
import { NonReplayableWarning } from "@/components/retention-warning";
import { StateBadge } from "@/components/ui";
import { decisionDescription } from "@/lib/decision";
import { formatScoreValue } from "@/lib/governed";
import {
  formatCost,
  formatDeltaInterval,
  formatNumber,
  formatP95Latency,
  formatPercent,
  formatSignedPoints,
} from "@/lib/format";
import type { EvaluationDecision, EvaluationDetail } from "@/lib/types";

function CaseLinks({
  caseIds,
  datasetId,
  revision,
}: {
  caseIds: string[];
  datasetId: string;
  revision: number;
}) {
  const uniqueIds = [...new Set(caseIds)];
  if (uniqueIds.length === 0) {
    return <span className="muted">None reported</span>;
  }
  return (
    <ul className="link-list">
      {uniqueIds.map((caseId) => (
        <li key={caseId}>
          <Link className="text-link" href={`/datasets/${encodeURIComponent(datasetId)}?revision=${revision}#case-${encodeURIComponent(caseId)}`}>
            {caseId}
          </Link>
        </li>
      ))}
    </ul>
  );
}

export function DecisionPanel({
  decision,
  detail,
}: {
  decision: EvaluationDecision;
  detail: EvaluationDetail;
}) {
  const passRate = decision.pass_rate ?? detail.pass_rate;
  const preAdjudication = decision.pre_adjudication_pass_rate ?? detail.pre_adjudication_pass_rate;
  const postAdjudication = decision.post_adjudication_pass_rate ?? detail.post_adjudication_pass_rate;
  const costPerSuccess = decision.cost_per_success ?? detail.cost_per_success;
  const p95Latency = decision.p95_latency_ms ?? detail.p95_latency_ms;
  const interval = decision.delta_interval_95;
  const lowerBound = interval?.[0];
  const toleranceRatio = detail.gate.tolerance_points / 100;
  const belowTolerance = lowerBound !== undefined && lowerBound < -toleranceRatio;
  const nonReplayable = decision.non_replayable === true || detail.non_replayable === true;

  return (
    <section className="panel decision-panel" aria-labelledby="decision-title">
      <div className="section-heading">
        <div>
          <p className="eyebrow">Release decision</p>
          <h2 id="decision-title">{decision.run_id}</h2>
          <p>{decisionDescription(decision.decision)}</p>
        </div>
        <div className="badge-row">
          <DecisionBadge value={decision.decision} />
          <StateBadge state={decision.state ?? detail.state} />
        </div>
      </div>

      {nonReplayable ? <NonReplayableWarning /> : null}

      <div className="completion-block">
        <div className="completion-label"><strong>Evidence completion</strong><span>{formatNumber(decision.completed)} / {formatNumber(decision.expected)} cases</span></div>
        <progress max={Math.max(decision.expected, 1)} value={decision.completed} aria-label="Evaluation cases completed">
          {formatNumber(decision.completed)} of {formatNumber(decision.expected)}
        </progress>
        {decision.completed < decision.expected || decision.decision === "pending" ? (
          <p className="notice notice-warning">Evidence is incomplete or pending. Missing cases and denominators are not passes.</p>
        ) : null}
      </div>

      <p className="muted">Pass-rate denominators include all submitted cases, not only completed or passing cases.</p>
      <div className="table-scroll" role="region" tabIndex={0} aria-label="Scrollable decision metrics">
        <table className="metric-table">
          <thead><tr><th scope="col">Measure</th><th scope="col">Baseline</th><th scope="col">Candidate</th></tr></thead>
          <tbody>
            <tr><th scope="row">Pass rate</th><td>{formatPercent(passRate?.baseline)}</td><td>{formatPercent(passRate?.candidate)}</td></tr>
            <tr><th scope="row">Pre-adjudication pass rate</th><td>{formatPercent(preAdjudication?.baseline)}</td><td>{formatPercent(preAdjudication?.candidate)}</td></tr>
            <tr><th scope="row">Post-adjudication pass rate</th><td>{formatPercent(postAdjudication?.baseline)}</td><td>{formatPercent(postAdjudication?.candidate)}</td></tr>
            <tr><th scope="row">Cost / success <small>(API cost units)</small></th><td>{formatCost(costPerSuccess?.baseline)}</td><td>{formatCost(costPerSuccess?.candidate)}</td></tr>
            <tr><th scope="row">p95 latency <small>(ceil(.95 × n)-th value)</small></th><td>{formatP95Latency(p95Latency?.baseline)}</td><td>{formatP95Latency(p95Latency?.candidate)}</td></tr>
          </tbody>
        </table>
      </div>

      <div className={`interval-card ${belowTolerance ? "interval-warning" : ""}`}>
        <div>
          <h3>Paired bootstrap interval</h3>
          <p className="interval-value">{formatDeltaInterval(interval)}</p>
        </div>
        <div>
          <p>95% percentile interval from 2,000 seeded case-cluster resamples. Multiple attempts on one case stay together.</p>
          <p>Configured lower bound: {formatSignedPoints(-toleranceRatio)}.</p>
          {interval ? (
            <p className={belowTolerance ? "text-warning" : "muted"}>
              {belowTolerance
                ? `The lower bound ${formatSignedPoints(lowerBound)} is below the configured tolerance; the numeric gate is inconclusive. Critical rules still apply independently.`
                : "The reported lower bound meets the numeric tolerance. Critical violations and incomplete mandatory evidence still apply independently."}
            </p>
          ) : <p className="text-warning">No interval was reported. Missing uncertainty evidence cannot be treated as a passing result.</p>}
        </div>
      </div>

      <div className="section-space">
        <h3>Failed rules and denominators</h3>
        {decision.failed_rules.length === 0 ? (
          <p className="muted">No failed rules were returned for this run state. This does not complete pending evidence.</p>
        ) : (
          <div className="table-scroll" role="region" tabIndex={0} aria-label="Scrollable failed release rules">
            <table>
              <thead><tr><th scope="col">Rule</th><th scope="col">Observed</th><th scope="col">Threshold</th><th scope="col">Denominator</th><th scope="col">Slice</th><th scope="col">Example cases</th></tr></thead>
              <tbody>
                {decision.failed_rules.map((rule, index) => (
                  <tr key={`${rule.rule}-${rule.slice}-${index}`}>
                    <th scope="row"><code>{rule.rule}</code></th>
                    <td>{formatScoreValue(rule.observed)}</td>
                    <td>{formatScoreValue(rule.threshold)}</td>
                    <td>{formatNumber(rule.denominator)}</td>
                    <td>{rule.slice}</td>
                    <td><CaseLinks caseIds={rule.example_case_ids ?? []} datasetId={detail.dataset.id} revision={detail.dataset.revision} /></td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </div>

      <div className="section-space">
        <h3>Decision example cases</h3>
        <CaseLinks caseIds={decision.example_case_ids} datasetId={detail.dataset.id} revision={detail.dataset.revision} />
      </div>
      <p className="muted">Adjudications append human decisions beside automated scores; they never rewrite the original score history.</p>
    </section>
  );
}
