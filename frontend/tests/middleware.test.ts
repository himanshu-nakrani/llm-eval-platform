import { describe, expect, it } from "vitest";
import { NextRequest } from "next/server";

import { SESSION_COOKIE } from "@/lib/auth-constants";
import { middleware } from "@/middleware";

describe("workbench authentication middleware", () => {
  it("allows the login page even when a stale cookie is present", () => {
    const request = new NextRequest("http://localhost/login", {
      headers: { cookie: `${SESSION_COOKIE}=stale-or-invalid` },
    });
    const response = middleware(request);
    expect(response.headers.get("location")).toBeNull();
  });

  it("redirects protected pages without a cookie to login", () => {
    const response = middleware(new NextRequest("http://localhost/evaluations"));
    expect(response.headers.get("location")).toBe("http://localhost/login");
  });

  it("allows protected pages with a cookie for server-side validation", () => {
    const request = new NextRequest("http://localhost/evaluations", {
      headers: { cookie: `${SESSION_COOKIE}=encrypted-session` },
    });
    expect(middleware(request).headers.get("location")).toBeNull();
  });
});
