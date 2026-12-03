"use client";

import { useEffect, useLayoutEffect, useState } from "react";

import { requestAuth } from "../auth/client";
import { authMessages } from "../auth/session";

type Session = {
  id: string;
  created_at: string;
  last_activity_at: string;
  expires_at: string;
  current: boolean;
};

type List = { status: "loading" } | { status: "error"; message: string } | { status: "ready"; sessions: Session[] };

function isSession(row: unknown): row is Session {
  return typeof row === "object" && row !== null
    && "id" in row && typeof row.id === "string"
    && /^[a-f0-9]{8}(?:-[a-f0-9]{4}){3}-[a-f0-9]{12}$/i.test(row.id)
    && "created_at" in row && typeof row.created_at === "string" && Number.isFinite(Date.parse(row.created_at))
    && "last_activity_at" in row && typeof row.last_activity_at === "string" && Number.isFinite(Date.parse(row.last_activity_at))
    && "expires_at" in row && typeof row.expires_at === "string" && Number.isFinite(Date.parse(row.expires_at))
    && "current" in row && typeof row.current === "boolean";
}

function Timestamp({ value }: { value: string }) {
  return <time dateTime={value}>{new Date(value).toLocaleString()}</time>;
}

const button = "rounded-lg border px-3 py-2 text-sm font-semibold disabled:opacity-50";

export function SessionPanel({
  csrfToken,
  activityIntervalSeconds,
  onSessionEnded,
  sessionSignal,
  busy,
  mutate,
}: {
  csrfToken: string;
  activityIntervalSeconds: number;
  onSessionEnded: () => void;
  sessionSignal: AbortSignal;
  busy: boolean;
  mutate: (path: "logout-all" | `sessions/${string}`, endsSession: boolean) => Promise<boolean>;
}) {
  const [list, setList] = useState<List>({ status: "loading" });
  const [attempt, setAttempt] = useState(0);
  const [feedback, setFeedback] = useState("");

  useLayoutEffect(() => {
    const controller = new AbortController();
    const signal = AbortSignal.any([controller.signal, sessionSignal]);
    async function load() {
      const result = await requestAuth("sessions", { signal });
      if (signal.aborted) return;
      if (result.kind === "unauthenticated") {
        onSessionEnded();
        return;
      }
      if (result.kind !== "ok") {
        setList({ status: "error", message: authMessages[result.kind === "not-found" ? "malformed" : result.kind] });
        return;
      }
      const data: unknown = await result.response.json().catch(() => null);
      if (signal.aborted) return;
      setList(Array.isArray(data) && data.every(isSession)
        ? { status: "ready", sessions: data }
        : { status: "error", message: authMessages.malformed });
    }
    void load();
    return () => controller.abort();
  }, [attempt, onSessionEnded, sessionSignal]);

  useEffect(() => {
    const controller = new AbortController();
    const signal = AbortSignal.any([controller.signal, sessionSignal]);
    let lastAttempt = -Infinity;
    async function reportActivity(event: Event) {
      if (signal.aborted || !event.isTrusted || document.visibilityState !== "visible") return;
      const now = performance.now();
      if (now - lastAttempt < activityIntervalSeconds * 1_000) return;
      lastAttempt = now;
      const result = await requestAuth("activity", {
        method: "POST", csrfToken, signal,
      });
      if (!signal.aborted && result.kind === "unauthenticated") onSessionEnded();
    }
    window.addEventListener("pointerdown", reportActivity);
    window.addEventListener("keydown", reportActivity);
    return () => {
      window.removeEventListener("pointerdown", reportActivity);
      window.removeEventListener("keydown", reportActivity);
      controller.abort();
    };
  }, [activityIntervalSeconds, csrfToken, onSessionEnded, sessionSignal]);

  async function revoke(session?: Session) {
    const message = session
      ? "Sign out this session?"
      : "Sign out of all devices, including this one?";
    if (!window.confirm(message)) return;
    setFeedback("");
    const path = session ? `sessions/${session.id}` as const : "logout-all";
    const updated = await mutate(path, !session || session.current);
    if (updated && session) {
      setList((previous) => previous.status === "ready" ? {
        status: "ready",
        sessions: previous.sessions.filter(({ id }) => id !== session.id),
      } : previous);
      setFeedback("Session signed out.");
    }
  }

  return (
    <section aria-labelledby="sessions-heading" className="mt-8 rounded-2xl border border-slate-200 bg-white p-6 shadow-sm sm:p-8">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <h2 id="sessions-heading" className="text-xl font-semibold">Active sessions</h2>
        <button
          type="button"
          className={`${button} border-red-200 text-red-800`}
          disabled={busy}
          onClick={() => void revoke()}
        >
          Sign out of all devices
        </button>
      </div>
      {list.status === "loading" && <p className="mt-4 text-slate-600" role="status">Loading sessions…</p>}
      {list.status === "error" && (
        <div className="mt-4 flex flex-wrap items-center gap-3">
          <p className="text-red-700" role="alert">{list.message}</p>
          <button
            type="button"
            className={`${button} border-slate-300`}
            onClick={() => { setList({ status: "loading" }); setAttempt(attempt + 1); }}
          >
            Try again
          </button>
        </div>
      )}
      {list.status === "ready" && (
        list.sessions.length === 0 ? <p className="mt-4 text-slate-600">No active sessions.</p> : (
          <ul className="mt-4 divide-y divide-slate-100">
            {list.sessions.map((session) => (
              <li key={session.id} className="flex flex-wrap items-start justify-between gap-3 py-4">
                <div>
                  <p className="font-medium">{session.current ? "This session" : `Session ${session.id.slice(-8)}`}</p>
                  <dl className="mt-1 grid grid-cols-[auto_1fr] gap-x-3 text-sm text-slate-600">
                    <dt>Signed in</dt><dd><Timestamp value={session.created_at} /></dd>
                    <dt>Last active</dt><dd><Timestamp value={session.last_activity_at} /></dd>
                    <dt>Expires</dt><dd><Timestamp value={session.expires_at} /></dd>
                  </dl>
                </div>
                {!session.current && (
                  <button
                    type="button"
                    className={`${button} border-slate-300`}
                    aria-label={`Sign out session ${session.id.slice(-8)}`}
                    disabled={busy}
                    onClick={() => void revoke(session)}
                  >
                    Sign out
                  </button>
                )}
              </li>
            ))}
          </ul>
        )
      )}
      {feedback && <p role="status" className="mt-3 text-teal-900">{feedback}</p>}
    </section>
  );
}
