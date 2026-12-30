import { renderToStaticMarkup } from "react-dom/server";
import { describe, expect, it, vi } from "vitest";

vi.mock("@/lib/auth-actions", () => ({ loginAction: vi.fn() }));

import { LoginForm } from "@/components/login-form";

describe("LoginForm password-manager hints", () => {
  it("does not invite password managers to store the reviewer API key", () => {
    const html = renderToStaticMarkup(<LoginForm />);

    expect(html).toMatch(/autocomplete="off"/i);
    expect(html).not.toMatch(/autocomplete="current-password"/i);
    expect(html).toContain('data-1p-ignore="true"');
    expect(html).toContain('data-lpignore="true"');
  });
});
