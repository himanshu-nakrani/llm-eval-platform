export default function CalibrationReportLoading() {
  return (
    <div className="loading-state" role="status" aria-live="polite">
      <span className="loading-indicator" aria-hidden="true" />
      <span>Loading the persisted calibration report…</span>
    </div>
  );
}
