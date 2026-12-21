"use client";

import { useCallback, useEffect, useLayoutEffect, useRef, useState } from "react";

import { announceSessionChange, requestAuth } from "../auth/client";
import { ACCOUNT, signInPath, type SessionEnd } from "../auth/routes";
import { authMessages, type Session } from "../auth/session";
import { useAuthSession } from "../auth/use-auth-session";
import { SessionPanel } from "./session-panel";
import { WorkspacePanel } from "./workspace-panel";

export function AccountSession({ signedIn, workspaceOutcome }: { signedIn: boolean; workspaceOutcome?: string }) {
  const { state, refresh, pause, privateContent } = useAuthSession();
  const announced = useRef(false);
  const leaving = useRef(false);

  const endSession = useCallback((reason: SessionEnd = "session-ended") => {
    if (leaving.current) return;
    leaving.current = true;
    pause();
    announceSessionChange();
    window.location.replace(signInPath(ACCOUNT, reason));
  }, [pause]);

  useEffect(() => {
    if (state.kind === "unauthenticated") endSession();
    if (signedIn && state.kind === "authenticated" && !announced.current) {
      announced.current = true;
      window.history.replaceState(null, "", ACCOUNT);
      announceSessionChange();
    }
  }, [endSession, signedIn, state.kind]);

  if (state.kind === "checking" || state.kind === "unauthenticated") {
    return <p className="mt-6" role="status">Checking your session…</p>;
  }
  if (state.kind !== "authenticated") {
    return (
      <div className="mt-6">
        <p role="alert">{authMessages[state.kind]}</p>
        <button className="mt-3 font-semibold underline" onClick={refresh} type="button">Try again</button>
      </div>
    );
  }
  const { session, activityIntervalSeconds, signal } = state;
  return (
    <div ref={privateContent}>
      <AccountActions
        key={session.user.id}
        session={session}
        activityIntervalSeconds={activityIntervalSeconds}
        onSessionEnded={endSession}
        sessionSignal={signal}
        workspaceOutcome={workspaceOutcome}
      />
    </div>
  );
}

function AccountActions({
  session, activityIntervalSeconds, onSessionEnded, sessionSignal, workspaceOutcome,
}: {
  session: Session;
  activityIntervalSeconds: number;
  onSessionEnded: (reason?: SessionEnd) => void;
  sessionSignal: AbortSignal;
  workspaceOutcome?: string;
}) {
  const csrfToken = session.csrf_token;
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const mutation = useRef<{
    controller: AbortController;
    endsSession: boolean;
    authenticationRejected: boolean;
  } | null>(null);
  useLayoutEffect(() => () => mutation.current?.controller.abort(), []);

  const onProtectedRequestRejected = useCallback(() => {
    if (mutation.current?.endsSession) {
      // A protected read may observe revocation before the logout response arrives.
      mutation.current.authenticationRejected = true;
      return;
    }
    onSessionEnded();
  }, [onSessionEnded]);

  async function mutate(path: "logout" | "logout-all" | `sessions/${string}`, endsSession: boolean) {
    if (mutation.current || sessionSignal.aborted) return false;
    const request = { controller: new AbortController(), endsSession, authenticationRejected: false };
    mutation.current = request;
    setBusy(true);
    setError("");
    const result = await requestAuth(path, {
      method: path.startsWith("sessions/") ? "DELETE" : "POST",
      csrfToken,
      signal: AbortSignal.any([request.controller.signal, sessionSignal]),
    });
    if (request.controller.signal.aborted || sessionSignal.aborted) return false;
    mutation.current = null;
    setBusy(false);

    if (result.kind === "ok" && result.response.status === 204) {
      if (endsSession) onSessionEnded("signed-out");
      return !endsSession;
    }
    if (result.kind === "unauthenticated" || request.authenticationRejected) {
      onSessionEnded();
      return false;
    }
    setError(result.kind === "ok" ? authMessages.malformed :
      result.kind === "not-found" ? "That session is no longer available." : authMessages[result.kind]);
    return false;
  }

  return (
    <>
      <section className="mt-8 rounded-2xl border border-slate-200 bg-white p-6 shadow-sm sm:p-8">
        {session.user.display_name && <p className="text-xl font-semibold">{session.user.display_name}</p>}
        <p className="mt-1 break-words text-slate-700">{session.user.email}</p>
        <button
          className="mt-6 rounded-lg border border-teal-900 px-4 py-2 text-sm font-semibold text-teal-900 disabled:opacity-50"
          disabled={busy}
          onClick={() => void mutate("logout", true)}
          type="button"
        >
          Sign out
        </button>
        {busy && <p className="mt-3" role="status">Signing out…</p>}
        {error && <p className="mt-3 text-red-700" role="alert">{error}</p>}
      </section>
      <WorkspacePanel csrfToken={csrfToken} signal={sessionSignal} email={session.user.email}
        outcome={workspaceOutcome} onSessionEnded={onProtectedRequestRejected} />
      <SessionPanel
        csrfToken={csrfToken}
        activityIntervalSeconds={activityIntervalSeconds}
        onSessionEnded={onProtectedRequestRejected}
        sessionSignal={sessionSignal}
        busy={busy}
        mutate={mutate}
      />
    </>
  );
}
