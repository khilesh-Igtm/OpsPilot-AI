"use client";

import { ACCOUNT, signInPath } from "./routes";
import { authMessages } from "./session";
import { useAuthSession } from "./use-auth-session";

const link = "rounded-lg border border-slate-300 bg-white px-4 py-2 text-sm font-semibold text-slate-900 hover:bg-slate-50";

export function AuthNavigation() {
  const { state, refresh } = useAuthSession();

  return (
    <nav aria-label="Account" className="mt-6 flex flex-wrap items-center gap-4 text-sm">
      {state.kind === "checking" ? <p role="status">Checking your session…</p> :
        state.kind === "authenticated" ? <a className={link} href={ACCOUNT}>Your account</a> :
        state.kind === "unauthenticated" ? <a className={link} href={signInPath()}>Sign in</a> :
        <>
          <p role="status">{authMessages[state.kind]}</p>
          <button className={link} onClick={refresh} type="button">Retry session check</button>
        </>
      }
    </nav>
  );
}
