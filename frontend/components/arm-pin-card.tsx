import { JsonBlock } from "@/components/ui";
import type { ArmPin } from "@/lib/types";

export function ArmPinCard({ title, pin }: { title: string; pin: ArmPin }) {
  return (
    <article className="panel arm-pin-card">
      <h3>{title}</h3>
      <dl className="metadata-grid">
        <div><dt>App revision</dt><dd>{pin.app_revision}</dd></div>
        <div><dt>Prompt revision</dt><dd>{pin.prompt_revision}</dd></div>
        <div><dt>Model</dt><dd>{pin.model}</dd></div>
        <div><dt>Provider revision</dt><dd>{pin.provider_revision}</dd></div>
      </dl>
      <div className="form-grid two-columns section-space">
        <JsonBlock value={pin.adapter} label="Frozen adapter" />
        <JsonBlock value={pin.tool_fixtures} label="Tool fixtures" />
      </div>
    </article>
  );
}
