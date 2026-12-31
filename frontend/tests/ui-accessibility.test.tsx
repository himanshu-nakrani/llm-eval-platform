import { renderToStaticMarkup } from "react-dom/server";
import { describe, expect, it } from "vitest";

import { ActionFeedback, JsonBlock } from "@/components/ui";

describe("workbench accessibility primitives", () => {
  it("keeps polite and assertive feedback regions mounted while idle", () => {
    const html = renderToStaticMarkup(<ActionFeedback state={{ status: "idle" }} />);

    expect(html.match(/aria-live=/g)).toHaveLength(2);
    expect(html).toContain('aria-live="polite"');
    expect(html).toContain('aria-live="assertive"');
    expect(html.match(/aria-atomic="true"/g)).toHaveLength(2);
  });

  it("announces success politely and errors assertively", () => {
    const success = renderToStaticMarkup(
      <ActionFeedback state={{ status: "success", message: "Saved" }} />,
    );
    const error = renderToStaticMarkup(
      <ActionFeedback state={{ status: "error", message: "Rejected" }} />,
    );

    expect(success).toContain("Saved");
    expect(success).toContain('aria-live="polite"');
    expect(error).toContain("Rejected");
    expect(error).toContain('aria-live="assertive"');
  });

  it("names focusable JSON evidence regions", () => {
    const labelled = renderToStaticMarkup(
      <JsonBlock value={{ step: "retrieve" }} label="Allowlisted attributes" />,
    );
    const unlabelled = renderToStaticMarkup(<JsonBlock value={{ ok: true }} />);

    expect(labelled).toContain('role="region"');
    expect(labelled).toContain('aria-label="Allowlisted attributes"');
    expect(unlabelled).toContain('aria-label="JSON evidence"');
  });
});
