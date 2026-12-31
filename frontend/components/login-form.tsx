"use client";

import { useActionState } from "react";

import { initialActionState } from "@/components/form-shared";
import { ActionFeedback } from "@/components/ui";
import { loginAction } from "@/lib/auth-actions";

export function LoginForm() {
  const [state, formAction, pending] = useActionState(
    loginAction,
    initialActionState,
  );

  return (
    <form className="form-stack" action={formAction} aria-busy={pending}>
      <div className="field">
        <label htmlFor="api-key">Backend API key</label>
        <input
          id="api-key"
          name="api_key"
          type="password"
          autoComplete="off"
          data-1p-ignore
          data-lpignore="true"
          spellCheck={false}
          aria-describedby="api-key-help"
          required
        />
        <small id="api-key-help">
          Use your own reviewer key. It is verified once, never displayed, and
          stored only in an encrypted, HTTP-only session cookie.
        </small>
      </div>
      <div>
        <button className="button button-primary" type="submit" disabled={pending}>
          {pending ? "Verifying…" : "Sign in"}
        </button>
      </div>
      <ActionFeedback state={state} />
    </form>
  );
}
