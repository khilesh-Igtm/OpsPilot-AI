"use client";

import { useCallback, useEffect, useState } from "react";
import { authorizationURL, connectionStatus, notices, WORKSPACE } from "./workspace-contract";
import { GmailPanel } from "./gmail-panel";
import { CalendarPanel } from "./calendar-panel";

export function WorkspacePanel({
  csrfToken, signal, outcome, onSessionEnded,
}: {
  csrfToken: string;
  signal: AbortSignal;
  outcome?: string;
  onSessionEnded: () => void;
}) {
  const [connection, setConnection] = useState<ReturnType<typeof connectionStatus>>(null);
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  const [emailTarget, setEmailTarget] = useState<string | null>(null);

  const request = useCallback(async (path = "", method = "GET", local?: AbortSignal) => {
    const timeLimit = AbortSignal.timeout(16_000);
    const response = await fetch(WORKSPACE + path, {
      method,
      headers: method === "GET" ? {} : { "X-CSRF-Token": csrfToken },
      cache: "no-store",
      redirect: "error",
      signal: AbortSignal.any(local ? [signal, local, timeLimit] : [signal, timeLimit]),
    });
    if (response.status === 401 && !signal.aborted && !local?.aborted) onSessionEnded();
    return response;
  }, [csrfToken, onSessionEnded, signal]);

  const readConnection = useCallback(async (local?: AbortSignal) => {
    try {
      const response = await request("", "GET", local);
      return response.ok ? connectionStatus(await response.json()) : null;
    } catch {
      return null;
    }
  }, [request]);

  const showConnection = useCallback((status: ReturnType<typeof connectionStatus>, local?: AbortSignal) => {
    if (signal.aborted || local?.aborted) return;
    setConnection(status);
    if (!status) setError("Connection status is temporarily unavailable.");
  }, [signal]);

  async function reload() {
    showConnection(await readConnection());
  }

  useEffect(() => {
    const local = new AbortController();
    void readConnection(local.signal).then((status) => showConnection(status, local.signal));
    return () => local.abort();
  }, [readConnection, showConnection]);

  async function mutate(capability?: "gmail" | "calendar" | "gmail_readonly" | "calendar_events") {
    if (busy || signal.aborted) return;
    setBusy(true);
    setEmailTarget(null);
    setError("");
    try {
      const response = await request(capability ? `/authorize/${capability}` : "", capability ? "POST" : "DELETE");
      if (signal.aborted) return;
      if (capability && response.ok) {
        const target = authorizationURL(await response.json());
        if (target && !signal.aborted) {
          window.location.assign(target);
          return;
        }
      }
      if (!capability && response.status === 204) {
        await reload();
        return;
      }
      setError(response.status === 409 ? "A connection change is in progress. Try again shortly."
        : "Google Workspace could not complete the request. Try again.");
      await reload();
    } catch {
      if (!signal.aborted) {
        setError("Google Workspace could not complete the request. Try again.");
        await reload();
      }
    } finally {
      if (!signal.aborted) setBusy(false);
    }
  }

  const notice = outcome && (outcome !== "connected" || connection?.status === "connected")
    ? notices.get(outcome) : undefined;
  return (
    <section className="mt-8 rounded-2xl border border-slate-200 bg-white p-6 shadow-sm sm:p-8" aria-labelledby="workspace-heading">
      <h2 className="text-xl font-semibold" id="workspace-heading">Google Workspace</h2>
      {notice && <p className="mt-3" role={outcome === "connected" ? "status" : "alert"}>{notice}</p>}
      {error && <p className="mt-3 text-red-700" role="alert">{error}</p>}
      {busy && <p className="mt-3" role="status">Updating Workspace permissions…</p>}
      {!connection && !error && <p className="mt-3" role="status">Checking Workspace permissions…</p>}
      {!connection && error && (
        <button className="mt-3 underline" type="button" onClick={() => { setError(""); void reload(); }}>
          Retry connection status
        </button>
      )}
      {connection?.status === "unconfigured" && <p className="mt-3">Workspace connections are unavailable.</p>}
      {connection && connection.status !== "unconfigured" && (
        <>
          {connection.status === "reconnect" && <p className="mt-3">Reconnect to renew Google permissions.</p>}
          {connection.status === "revoking" && (
            <p className="mt-3">Access is blocked locally. Retry disconnect to finish revoking it in Google.</p>
          )}
          <ul className="mt-4 grid gap-3 sm:grid-cols-2">
            {(["gmail", "calendar"] as const).map((capability) => {
              const label = capability === "gmail" ? "Gmail metadata" : "Calendar availability";
              return (
                <li className="rounded-lg border border-slate-200 p-4" key={capability}>
                  <p className="font-semibold">{label}</p>
                  <p className="text-sm">{connection[capability] ? "Connected" : "Disconnected"}</p>
                  {!connection[capability] && connection.status !== "revoking" && (
                    <button className="mt-3 text-sm font-semibold underline disabled:opacity-50" type="button"
                      disabled={busy} onClick={() => void mutate(capability)}>
                      {connection.status === "reconnect" ? "Reconnect" : "Connect"} {label}
                    </button>
                  )}
                </li>
              );
            })}
          </ul>
          {connection.gmail_agent_enabled && (
            connection.gmail_readonly
              ? !busy && <GmailPanel csrfToken={csrfToken} signal={signal} onSessionEnded={onSessionEnded}
                onReconnect={() => void mutate("gmail_readonly")}
                onPlanMeeting={connection.calendar_events && connection.calendar_agent_enabled ? (id) => {
                  setEmailTarget(id);
                  document.getElementById("calendar-heading")?.focus();
                } : undefined} />
              : connection.status !== "revoking" && (
                <button className="mt-4 block text-sm font-semibold underline disabled:opacity-50"
                  type="button" disabled={busy} onClick={() => void mutate("gmail_readonly")}>
                  {connection.status === "reconnect" ? "Reconnect Gmail read access" : "Grant Gmail read access"}
                </button>
              )
          )}
          {connection.calendar_agent_enabled && (
            connection.calendar_events
              ? !busy && <CalendarPanel key={emailTarget ?? "calendar"} csrfToken={csrfToken} signal={signal} emailTarget={emailTarget}
                onSessionEnded={onSessionEnded} onReconnect={() => void mutate("calendar_events")} />
              : connection.status !== "revoking" && (
                <button className="mt-4 block text-sm font-semibold underline disabled:opacity-50"
                  type="button" disabled={busy} onClick={() => void mutate("calendar_events")}>
                  {connection.status === "reconnect" ? "Reconnect Calendar event read access" : "Grant Calendar event read access"}
                </button>
              )
          )}
          {connection.status !== "disconnected" && (
            <button className="mt-4 text-sm font-semibold underline disabled:opacity-50" type="button"
              disabled={busy} onClick={() => void mutate()}>
              {connection.status === "revoking" ? "Retry Workspace disconnect" : "Disconnect Google Workspace"}
            </button>
          )}
        </>
      )}
    </section>
  );
}
