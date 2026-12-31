export function NonReplayableWarning() {
  return (
    <p className="notice notice-warning retention-warning" role="note">
      <strong>Retention evidence was purged.</strong> This run cannot be replayed. Any stored decision remains immutable.
    </p>
  );
}
