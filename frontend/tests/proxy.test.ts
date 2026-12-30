import { describe, expect, it } from "vitest";
import { NextRequest } from "next/server";

import { SESSION_COOKIE } from "@/lib/auth-constants";
import { proxy } from "@/proxy";

describe("workbench authentication proxy", () => {
  it("allows the login page even when a stale cookie is present", () => {
    const request = new NextRequest("http://localhost/login", {
      headers: { cookie: `${SESSION_COOKIE}=stale-or-invalid` },
    });
    const response = proxy(request);
    expect(response.headers.get("location")).toBeNull();
  });

  it("redirects protected pages without a cookie to login", () => {
    const response = proxy(new NextRequest("http://localhost/evaluations"));
    expect(response.headers.get("location")).toBe("http://localhost/login");
  });

  it("allows protected pages with a cookie for server-side validation", () => {
    const request = new NextRequest("http://localhost/evaluations", {
      headers: { cookie: `${SESSION_COOKIE}=encrypted-session` },
    });
    expect(proxy(request).headers.get("location")).toBeNull();
  });
});
