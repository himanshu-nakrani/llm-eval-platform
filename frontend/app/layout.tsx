import type { Metadata } from "next";
import Link from "next/link";
import type { ReactNode } from "react";

import { MainNavigation } from "@/components/main-navigation";
import { logoutAction } from "@/lib/auth-actions";
import { getSession } from "@/lib/session";

import "./globals.css";

export const metadata: Metadata = {
  title: {
    default: "Release Evidence Workbench",
    template: "%s · Release Evidence",
  },
  description: "Private trace, dataset, paired evaluation, and adjudication workbench.",
};

export default async function RootLayout({
  children,
}: Readonly<{ children: ReactNode }>) {
  const session = await getSession();

  return (
    <html lang="en">
      <body>
        <a className="skip-link" href="#main-content">Skip to main content</a>
        <header className="site-header">
          <div className="site-header-inner">
            <Link className="brand" href="/" aria-label="Release Evidence home">
              <span className="brand-mark" aria-hidden="true">EV</span>
              <span>Release Evidence</span>
            </Link>
            <div className="header-menu">
              <MainNavigation />
              <div className="auth-controls">
                {session ? (
                  <>
                    <span className="auth-identity">
                      <span>Signed in as</span>
                      <strong title={session.identity.reviewer_id}>{session.identity.reviewer_id}</strong>
                      <span>{session.identity.tenant_id}</span>
                    </span>
                    <form action={logoutAction}>
                      <button className="auth-logout" type="submit">Log out</button>
                    </form>
                  </>
                ) : (
                  <Link className="auth-login" href="/login">Log in</Link>
                )}
              </div>
            </div>
          </div>
        </header>
        <main id="main-content" className="site-main" tabIndex={-1}>{children}</main>
        <footer className="site-footer">
          <p>Private release evidence · Encrypted, HTTP-only reviewer sessions.</p>
        </footer>
      </body>
    </html>
  );
}
