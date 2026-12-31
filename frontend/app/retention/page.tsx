import type { Metadata } from "next";

import { PurgeRetentionForm } from "@/components/purge-retention-form";
import { RetentionTombstoneTable } from "@/components/retention-tombstones";
import { EmptyState, ErrorNotice, PageHeader } from "@/components/ui";
import { getRetentionTombstones } from "@/lib/api";
import { getSession } from "@/lib/session";

export const dynamic = "force-dynamic";
export const metadata: Metadata = { title: "Retention" };

export default async function RetentionPage() {
  const [sessionResult, tombstonesResult] = await Promise.allSettled([
    getSession(),
    getRetentionTombstones(),
  ]);
  const session = sessionResult.status === "fulfilled" ? sessionResult.value : null;
  const canPurge = session?.identity.roles.some(
    (role) => role === "reviewer" || role === "admin",
  ) ?? false;
  const tombstones = tombstonesResult.status === "fulfilled"
    ? tombstonesResult.value.tombstones
    : [];

  return (
    <div className="page-stack">
      <PageHeader
        eyebrow="Content-free audit"
        title="Retention"
        description="Inspect purged resource metadata and dependent runs. Only allowlisted tombstone fields are rendered; fixture content, trace payloads, and credentials are not requested."
      />

      {sessionResult.status === "rejected" ? (
        <ErrorNotice error={sessionResult.reason} title="Session identity could not be loaded" />
      ) : null}

      <section aria-labelledby="tombstone-list-title">
        <div className="section-heading">
          <div>
            <h2 id="tombstone-list-title">Retention tombstones</h2>
            <p className="muted">Resource type and ID, reason, actor, creation time, and dependent run IDs.</p>
          </div>
        </div>
        {tombstonesResult.status === "rejected" ? (
          <ErrorNotice error={tombstonesResult.reason} title="Retention tombstones could not be loaded" />
        ) : tombstones.length === 0 ? (
          <EmptyState title="No retention tombstones reported">
            The API returned no purged resources. This does not imply that retention evidence exists or that a run is replayable.
          </EmptyState>
        ) : <RetentionTombstoneTable tombstones={tombstones} />}
      </section>

      {session ? (
        canPurge ? <PurgeRetentionForm /> : (
          <section className="panel" aria-labelledby="retention-readonly-title">
            <h2 id="retention-readonly-title">Read-only retention access</h2>
            <p className="muted">Your current role can inspect tombstones but cannot purge evidence. Purge controls require a reviewer or admin role.</p>
          </section>
        )
      ) : (
        <EmptyState title="Sign in to inspect retention records" href="/login" actionLabel="Log in">
          Retention tombstones and purge controls require an authenticated workbench session.
        </EmptyState>
      )}
    </div>
  );
}
