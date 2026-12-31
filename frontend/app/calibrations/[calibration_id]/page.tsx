import type { Metadata } from "next";
import Link from "next/link";

import { CalibrationReport } from "@/components/calibration-report";
import { ErrorNotice, PageHeader } from "@/components/ui";
import { getCalibration } from "@/lib/api";

export const dynamic = "force-dynamic";
export const metadata: Metadata = { title: "Calibration report" };

export default async function CalibrationDetailPage({
  params,
}: {
  params: Promise<{ calibration_id: string }>;
}) {
  const { calibration_id: calibrationId } = await params;
  try {
    const calibration = await getCalibration(calibrationId);
    return (
      <div className="page-stack">
        <PageHeader
          eyebrow="Pinned grader calibration"
          title={calibration.id}
          description={`Grader ${calibration.grader_revision} · rubric revision ${calibration.rubric_revision} · baseline prompt ${calibration.baseline_prompt_revision?.trim() || "missing (legacy)"} · candidate prompt ${calibration.candidate_prompt_revision?.trim() || "missing (legacy)"}`}
          actions={<Link className="button button-secondary" href="/calibrations">Back to calibrations</Link>}
        />
        <CalibrationReport calibration={calibration} />
      </div>
    );
  } catch (error) {
    return (
      <div className="page-stack">
        <PageHeader
          eyebrow="Pinned grader calibration"
          title="Calibration report unavailable"
          actions={<Link className="button button-secondary" href="/calibrations">Back to calibrations</Link>}
        />
        <ErrorNotice error={error} title="The persisted calibration could not be loaded" />
      </div>
    );
  }
}
