import type { Metadata } from "next";

import {
  CalibrationForm,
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
        description="Pin a grader and rubric to 100 double-reviewed outcomes, then inspect the persisted agreement report and automated-quality kill switch."
      />
      <div className="content-with-sidebar">
        <CalibrationForm />
        <div className="page-stack">
          <LatestCalibrationLookup />
          <EmptyState title="No calibration report selected">
            This page does not infer a latest report without exact grader and rubric pins. Create a report or use the lookup to open persisted evidence.
          </EmptyState>
        </div>
      </div>
    </div>
  );
}
