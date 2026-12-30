import Link from "next/link";

export default function NotFound() {
  return (
    <section className="empty-state">
      <p className="eyebrow">404</p>
      <h1>Page not found</h1>
      <p>The requested workbench page does not exist. Cross-tenant API records also remain unavailable.</p>
      <Link className="button button-secondary" href="/">Return to overview</Link>
    </section>
  );
}
