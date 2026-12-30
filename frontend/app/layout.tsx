import type { Metadata } from "next";
import Link from "next/link";
import type { ReactNode } from "react";

import "./globals.css";

export const metadata: Metadata = {
  title: {
    default: "Release Evidence Workbench",
    template: "%s · Release Evidence",
  },
  description: "Private trace, dataset, paired evaluation, and adjudication workbench.",
};

const navigation = [
  { href: "/", label: "Overview" },
  { href: "/traces", label: "Traces" },
  { href: "/datasets", label: "Datasets" },
  { href: "/evaluations", label: "Evaluations" },
  { href: "/reviews", label: "Reviews" },
];

export default function RootLayout({ children }: Readonly<{ children: ReactNode }>) {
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
            <nav className="main-nav" aria-label="Primary navigation">
              {navigation.map((item) => <Link key={item.href} href={item.href}>{item.label}</Link>)}
            </nav>
          </div>
        </header>
        <main id="main-content" className="site-main">{children}</main>
        <footer className="site-footer">
          <p>Private release evidence · API credentials remain on the server.</p>
        </footer>
      </body>
    </html>
  );
}
