import Link from "next/link";

import { formatDateTime } from "@/lib/format";
import type { RetentionTombstone } from "@/lib/types";

export function RetentionTombstoneTable({
  tombstones,
}: {
  tombstones: RetentionTombstone[];
}) {
  return (
    <div className="table-scroll" role="region" tabIndex={0} aria-label="Scrollable retention tombstones">
      <table>
        <caption>Content-free audit metadata only; no fixture content or trace payloads are included.</caption>
        <thead>
          <tr>
            <th scope="col">Resource type</th>
            <th scope="col">Resource ID</th>
            <th scope="col">Reason</th>
            <th scope="col">Actor</th>
            <th scope="col">Created</th>
            <th scope="col">Dependent runs</th>
          </tr>
        </thead>
        <tbody>
          {tombstones.map((tombstone) => (
            <tr key={`${tombstone.resource_type}:${tombstone.resource_id}`}>
              <td>{tombstone.resource_type}</td>
              <td><code>{tombstone.resource_id}</code></td>
              <td>{tombstone.reason}</td>
              <td>{tombstone.actor}</td>
              <td>{formatDateTime(tombstone.created_at)}</td>
              <td>
                {tombstone.dependent_run_ids.length === 0 ? (
                  <span className="muted">None reported</span>
                ) : (
                  <ul className="link-list">
                    {tombstone.dependent_run_ids.map((runId) => (
                      <li key={runId}>
                        <Link className="text-link" href={`/evaluations/${encodeURIComponent(runId)}`}>{runId}</Link>
                      </li>
                    ))}
                  </ul>
                )}
              </td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}
