import Link from "next/link";

import { DecisionBadge } from "@/components/decision-badge";
import { NonReplayableWarning } from "@/components/retention-warning";
import { StateBadge } from "@/components/ui";
import { formatDateTime } from "@/lib/format";
import type { EvaluationSummary } from "@/lib/types";

export function EvaluationTable({ evaluations }: { evaluations: EvaluationSummary[] }) {
  return (
    <div className="table-scroll" role="region" tabIndex={0} aria-label="Scrollable evaluation runs">
      <table>
        <thead>
          <tr><th scope="col">Run</th><th scope="col">Dataset pin</th><th scope="col">State</th><th scope="col">Decision</th><th scope="col">Created</th></tr>
        </thead>
        <tbody>
          {evaluations.map((evaluation) => {
            const datasetId = evaluation.dataset?.id ?? evaluation.dataset_id;
            const revision = evaluation.dataset?.revision ?? evaluation.dataset_revision;
            return (
              <tr key={evaluation.run_id}>
                <th scope="row"><Link className="text-link" href={`/evaluations/${encodeURIComponent(evaluation.run_id)}`}>{evaluation.run_id}</Link></th>
                <td>{datasetId ?? "Not reported"}{revision === undefined ? "" : ` · r${revision}`}</td>
                <td><StateBadge state={evaluation.state} /></td>
                <td>
                  {evaluation.decision ? <DecisionBadge value={evaluation.decision} /> : <span className="muted">Open report</span>}
                  {evaluation.non_replayable === true ? <NonReplayableWarning /> : null}
                </td>
                <td>{formatDateTime(evaluation.created_at)}</td>
              </tr>
            );
          })}
        </tbody>
      </table>
    </div>
  );
}
