"use client";

import { useCallback, useEffect, useState } from "react";
import { authorizationURL, connectionStatus, notices, WORKSPACE } from "./workspace-contract";
import { GmailPanel } from "./gmail-panel";
import { CalendarPanel } from "./calendar-panel";
import { ApprovalPanel, type Draft } from "./approval-panel";
import { VoicePanel } from "./voice-panel";

export function WorkspacePanel({
  csrfToken, signal, email, outcome, onSessionEnded,
}: {
  csrfToken: string;
  signal: AbortSignal;
  email: string;
  outcome?: string;
  onSessionEnded: () => void;
}) {
  const [connection, setConnection] = useState<ReturnType<typeof connectionStatus>>(null);
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  const [emailTarget, setEmailTarget] = useState<string | null>(null);
  const [proposal, setProposal] = useState<{ serial: number; draft: Draft } | null>(null);

  function stage(draft: Draft) {
    setProposal((previous) => ({ serial: (previous?.serial ?? 0) + 1, draft }));
    requestAnimationFrame(() => document.getElementById("approval-heading")?.scrollIntoView());
  }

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

  async function mutate(capability?: "gmail" | "calendar" | "gmail_readonly" | "calendar_events" | "gmail_send" | "calendar_write") {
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
    <>
    <section id="assistant" className="dashboard-section" aria-labelledby="assistant-title">
      <h2 id="assistant-title">Assistant</h2>
          {!busy && connection?.status === "connected" &&
            ((connection.gmail_agent_enabled && connection.gmail_readonly) ||
              (connection.calendar_agent_enabled && connection.calendar_events)) && (
              <VoicePanel csrfToken={csrfToken} signal={signal} emailTarget={emailTarget}
                onSessionEnded={onSessionEnded}
                onStageApproval={connection.approvals_enabled ? stage : undefined}
                writeAccess={{ gmail: connection.gmail_send, calendar: connection.calendar_write }} />
            )}
      {!connection && <p className="dashboard-muted">{error ? "Workspace connection status is unavailable." : "Checking assistant access…"}</p>}
      {connection && !(connection.status === "connected" &&
        ((connection.gmail_agent_enabled && connection.gmail_readonly) ||
          (connection.calendar_agent_enabled && connection.calendar_events))) &&
        <p className="dashboard-muted">Connect Gmail or Calendar read access to use text and voice commands. <a className="underline" href="#workspace-heading">Manage connections</a></p>}
    </section>
    <section className="dashboard-section" aria-labelledby="workspace-heading">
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
      {(!connection || connection.status === "unconfigured") && (
        <div className="mt-4 grid gap-3 sm:grid-cols-2">
          <div id="gmail" className="scroll-mt-5">
            <h3 className="font-semibold">Gmail</h3>
            <p className="dashboard-muted">{!connection && !error ? "Checking connection…" : "Gmail workflows are unavailable."}</p>
          </div>
          <div id="calendar" className="scroll-mt-5">
            <h3 className="font-semibold">Calendar</h3>
            <p className="dashboard-muted">{!connection && !error ? "Checking connection…" : "Calendar workflows are unavailable."}</p>
          </div>
        </div>
      )}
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
          {connection.approvals_enabled && connection.status !== "revoking" && (
            <div className="mt-3 flex flex-wrap gap-3 text-sm">
              {!connection.gmail_send && <button disabled={busy} className="underline" type="button"
                onClick={() => void mutate("gmail_send")}>Grant Gmail send access</button>}
              {!connection.calendar_write && <button disabled={busy} className="underline" type="button"
                onClick={() => void mutate("calendar_write")}>Grant owned Calendar write access</button>}
            </div>
          )}
          <div id="gmail" className="scroll-mt-5">
          {connection.gmail_agent_enabled && (
            connection.gmail_readonly
              ? !busy && <GmailPanel csrfToken={csrfToken} signal={signal} onSessionEnded={onSessionEnded}
                onReconnect={() => void mutate("gmail_readonly")}
                onStageApproval={connection.gmail_send && connection.approvals_enabled ? stage : undefined}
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
          {!connection.gmail_agent_enabled && <p className="mt-4 text-sm text-slate-600">Gmail workflows are unavailable.</p>}
          </div>
          <div id="calendar" className="scroll-mt-5">
          {connection.calendar_agent_enabled && (
            connection.calendar_events
              ? !busy && <CalendarPanel key={emailTarget ?? "calendar"} csrfToken={csrfToken} signal={signal} emailTarget={emailTarget}
                onStageApproval={connection.approvals_enabled && (connection.calendar_write || connection.gmail_send) ? stage : undefined}
                onSessionEnded={onSessionEnded} onReconnect={() => void mutate("calendar_events")} />
              : connection.status !== "revoking" && (
                <button className="mt-4 block text-sm font-semibold underline disabled:opacity-50"
                  type="button" disabled={busy} onClick={() => void mutate("calendar_events")}>
                  {connection.status === "reconnect" ? "Reconnect Calendar event read access" : "Grant Calendar event read access"}
                </button>
              )
          )}
          {!connection.calendar_agent_enabled && <p className="mt-4 text-sm text-slate-600">Calendar workflows are unavailable.</p>}
          </div>
          {connection.status !== "disconnected" && (
            <button className="mt-4 text-sm font-semibold underline disabled:opacity-50" type="button"
              disabled={busy} onClick={() => void mutate()}>
              {connection.status === "revoking" ? "Retry Workspace disconnect" : "Disconnect Google Workspace"}
            </button>
          )}
        </>
      )}
    </section>
    <div id="approvals" className="mb-5 scroll-mt-5">
    {!busy && <ApprovalPanel csrfToken={csrfToken} signal={signal} email={email}
      onSessionEnded={onSessionEnded} seedDraft={proposal} />}
    </div>
    </>
  );
}
