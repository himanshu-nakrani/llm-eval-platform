export default function RetentionLoading() {
  return (
    <div className="loading-state" role="status" aria-live="polite">
      <span className="loading-indicator" aria-hidden="true" />
      <span>Loading content-free retention tombstones…</span>
    </div>
  );
}
