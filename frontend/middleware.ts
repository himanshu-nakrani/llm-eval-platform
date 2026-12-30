import { NextResponse } from "next/server";
import type { NextRequest } from "next/server";

import { SESSION_COOKIE } from "@/lib/auth-constants";

const staticFilePattern =
  /\.(?:css|js|map|json|png|jpe?g|gif|svg|webp|ico|woff2?|ttf|txt|xml)$/i;

export function middleware(request: NextRequest) {
  const { pathname } = request.nextUrl;
  if (staticFilePattern.test(pathname)) {
    return NextResponse.next();
  }

  if (pathname === "/login") {
    return NextResponse.next();
  }

  const hasSessionCookie = request.cookies.has(SESSION_COOKIE);
  if (!hasSessionCookie) {
    return NextResponse.redirect(new URL("/login", request.url));
  }
  return NextResponse.next();
}

export const config = {
  matcher: ["/((?!_next/).*)"],
};
