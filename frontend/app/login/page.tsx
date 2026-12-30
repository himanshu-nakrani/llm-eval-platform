import type { Metadata } from "next";
import { redirect } from "next/navigation";

import { LoginForm } from "@/components/login-form";
import { getSession } from "@/lib/session";

export const metadata: Metadata = {
  title: "Reviewer sign in",
  description: "Authenticate with your own backend API key.",
};

export default async function LoginPage() {
  if (await getSession()) {
    redirect("/");
  }
  return (
    <div className="login-layout">
      <section className="panel login-panel" aria-labelledby="login-title">
        <div>
          <p className="eyebrow">Reviewer authentication</p>
          <h1 id="login-title">Sign in to the workbench</h1>
          <p className="page-description">
            Your backend identity determines the tenant and reviewer used for
            every workbench read and mutation.
          </p>
        </div>
        <LoginForm />
      </section>
    </div>
  );
}
