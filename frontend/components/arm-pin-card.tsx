import { isFixtureRef, safeAdapterOrigin } from "@/lib/governed";
import type { ArmPin } from "@/lib/types";

export function ArmPinCard({ title, pin }: { title: string; pin: ArmPin }) {
  const adapter = pin.adapter.type === "fixture"
    ? isFixtureRef(pin.adapter.ref) ? pin.adapter.ref : "Invalid fixture reference"
    : safeAdapterOrigin(pin.adapter.url) ?? "Invalid adapter URL";
  const toolFixtures = Object.entries(pin.tool_fixtures ?? {});
  return (
    <article className="panel arm-pin-card">
      <h3>{title}</h3>
      <dl className="metadata-grid">
        <div><dt>App revision</dt><dd>{pin.app_revision}</dd></div>
        <div><dt>Prompt revision</dt><dd>{pin.prompt_revision}</dd></div>
        <div><dt>Model</dt><dd>{pin.model}</dd></div>
        <div><dt>Provider revision</dt><dd>{pin.provider_revision}</dd></div>
        <div><dt>Adapter</dt><dd>{adapter}</dd></div>
        <div><dt>HTTP payload approval</dt><dd>{pin.payload_approval ? "Approved · redacted" : "Not approved"}</dd></div>
      </dl>
      <div className="section-space">
        <h4>Governed tool fixture references</h4>
        {toolFixtures.length === 0 ? <p className="muted">None pinned.</p> : (
          <ul className="evidence-list">
            {toolFixtures.map(([name, ref]) => (
              <li key={name}>
                <strong>{/^[A-Za-z0-9_.-]{1,64}$/.test(name) ? name : "Fixture name withheld"}</strong>
                <small>{isFixtureRef(ref) ? ref : "Fixture reference withheld"}</small>
              </li>
            ))}
          </ul>
        )}
      </div>
    </article>
  );
}
