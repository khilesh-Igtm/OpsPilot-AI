"use client";

import { useEffect, useState } from "react";

type Session = {
  id: string;
  created_at: string;
  last_activity_at: string;
  expires_at: string;
  current: boolean;
};

type List = { status: "loading" | "error" } | { status: "ready"; sessions: Session[] };

function isSession(row: unknown): row is Session {
  return typeof row === "object" && row !== null
    && "id" in row && typeof row.id === "string"
    && "created_at" in row && typeof row.created_at === "string"
    && "last_activity_at" in row && typeof row.last_activity_at === "string"
    && "expires_at" in row && typeof row.expires_at === "string"
    && "current" in row && typeof row.current === "boolean";
}

function Timestamp({ value }: { value: string }) {
  return <time dateTime={value}>{new Date(value).toLocaleString()}</time>;
}

const button = "rounded-lg border px-3 py-2 text-sm font-semibold disabled:opacity-50";

export function SessionPanel({
  csrfToken,
  activityIntervalSeconds,
}: {
  csrfToken: string;
  activityIntervalSeconds: number;
}) {
  const [list, setList] = useState<List>({ status: "loading" });
  const [attempt, setAttempt] = useState(0);
  const [busy, setBusy] = useState(false);
  const [feedback, setFeedback] = useState("");
  const [error, setError] = useState("");

  useEffect(() => {
    const controller = new AbortController();
    async function load() {
      try {
        const response = await fetch("/api/auth/sessions", {
          cache: "no-store",
          signal: AbortSignal.any([controller.signal, AbortSignal.timeout(16_000)]),
        });
        if (controller.signal.aborted) return;
        if (response.status === 401) {
          window.location.replace("/");
          return;
        }
        if (!response.ok) throw new Error("Unable to list sessions");
        const data: unknown = await response.json();
        if (!Array.isArray(data) || !data.every(isSession)) throw new Error("Invalid session list");
        if (!controller.signal.aborted) setList({ status: "ready", sessions: data });
      } catch {
        if (!controller.signal.aborted) setList({ status: "error" });
      }
    }
    void load();
    return () => controller.abort();
  }, [attempt]);

  useEffect(() => {
    const controller = new AbortController();
    let lastAttempt = -Infinity;
    async function reportActivity(event: Event) {
      if (!event.isTrusted || document.visibilityState !== "visible") return;
      const now = performance.now();
      if (now - lastAttempt < activityIntervalSeconds * 1_000) return;
      lastAttempt = now;
      try {
        const response = await fetch("/api/auth/activity", {
          method: "POST",
          headers: { "X-CSRF-Token": csrfToken },
          cache: "no-store",
          signal: AbortSignal.any([controller.signal, AbortSignal.timeout(16_000)]),
        });
        if (!controller.signal.aborted && response.status === 401) window.location.replace("/");
      } catch {
        // A future interaction can try again.
      }
    }
    window.addEventListener("pointerdown", reportActivity);
    window.addEventListener("keydown", reportActivity);
    return () => {
      window.removeEventListener("pointerdown", reportActivity);
      window.removeEventListener("keydown", reportActivity);
      controller.abort();
    };
  }, [activityIntervalSeconds, csrfToken]);

  async function revoke(session?: Session) {
    const message = session
      ? "Sign out this session?"
      : "Sign out of all devices, including this one?";
    if (!window.confirm(message)) return;
    setBusy(true);
    setFeedback("");
    setError("");
    try {
      const path = session ? `sessions/${encodeURIComponent(session.id)}` : "logout-all";
      const response = await fetch(`/api/auth/${path}`, {
        method: session ? "DELETE" : "POST",
        headers: { "X-CSRF-Token": csrfToken },
        cache: "no-store",
        signal: AbortSignal.timeout(16_000),
      });
      if (response.status === 401
        || (response.status === 204 && (!session || session.current))) {
        window.location.replace("/");
        return;
      }
      if (response.status === 204 && session) {
        setList((previous) => previous.status === "ready" ? {
          status: "ready",
          sessions: previous.sessions.filter(({ id }) => id !== session.id),
        } : previous);
        setFeedback("Session signed out.");
      } else {
        setError("Could not sign out. Try again.");
      }
    } catch {
      setError("Could not sign out. Try again.");
    } finally {
      setBusy(false);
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
          <p className="text-red-700" role="alert">Could not load your sessions.</p>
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
      {error && <p className="mt-3 text-red-700" role="alert">{error}</p>}
    </section>
  );
}
