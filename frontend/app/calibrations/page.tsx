import type { Metadata } from "next";

import {
  CalibrationEvidenceNotice,
  LatestCalibrationLookup,
} from "@/components/calibration-form";
import { EmptyState, PageHeader } from "@/components/ui";

export const metadata: Metadata = { title: "Grader calibration" };

export default function CalibrationsPage() {
  return (
    <div className="page-stack">
      <PageHeader
        eyebrow="EV-08 grader quality gate"
        title="Grader calibration"
        description="Inspect read-only historical agreement reports using exact grader, rubric, and baseline/candidate prompt-pair pins. Automated nuance approval is disabled."
      />
      <div className="content-with-sidebar">
        <CalibrationEvidenceNotice />
        <div className="page-stack">
          <LatestCalibrationLookup />
          <EmptyState title="No calibration report selected">
            This page does not infer a latest report without exact grader, rubric, and prompt-pair pins. Use the lookup to open persisted read-only evidence.
          </EmptyState>
        </div>
      </div>
    </div>
  );
}
