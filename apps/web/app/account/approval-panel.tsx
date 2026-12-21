"use client";

import { useCallback, useEffect, useState, type FormEvent } from "react";

import { APPROVALS, approval, approvals, kinds, type Action, type Kind } from "./approval-contract";

type Entry = NonNullable<ReturnType<typeof approval>>;
export type Draft = { kind: Kind; values?: Partial<Record<string, string>> };

const labels: Record<Kind, string> = {
  gmail_send: "Send email", gmail_reply: "Reply to Gmail message",
  calendar_create: "Create Calendar event", calendar_update: "Update Calendar event",
  calendar_cancel: "Cancel Calendar event",
};
const help: Record<string, string> = {
  approval_changed: "The reviewed version changed. Reload the cards before deciding.",
  grant_changed: "The Workspace connection changed. Prepare a new approval.",
  insufficient: "Grant the required Workspace permission before preparing this approval.",
  reconnect: "Reconnect Google Workspace, then prepare a new approval.",
  invalid_command: "Check the recipients, ISO timestamps, title and other proposal fields.",
  test_recipient_required: "Use the dedicated recipient configured for the live smoke test.",
  notifications_required: "Choose all notifications for events with guests.",
  reply_changed: "Enter the source message’s reply address and exact reply subject.",
  unavailable: "The request is temporarily unavailable. Refresh to check its status.",
};

function seed(action: Action): Draft {
  if ("to" in action) return { kind: action.kind, values: {
    to: action.to.join(", "), subject: action.subject, body: action.body, target: action.target ?? "",
  } };
  if (action.kind === "calendar_cancel") return { kind: action.kind, values: {
    target: action.target, notifications: action.notifications,
  } };
  return { kind: action.kind, values: {
    title: action.title, description: action.description, start: action.start, end: action.end,
    zone: action.zone, attendees: action.attendees.join(", "), target: action.target ?? "",
    notifications: action.notifications,
  } };
}

function Editor({ draft, editing, busy, onSave }: {
  draft: Draft; editing?: boolean; busy: boolean; onSave: (action: Action) => void;
}) {
  const [kind, setKind] = useState(draft.kind);
  const defaults = draft.values ?? {};
  const mail = kind === "gmail_send" || kind === "gmail_reply";
  const field = "mt-1 block w-full rounded border px-2 py-1";
  function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const data = new FormData(event.currentTarget);
    const get = (name: string) => String(data.get(name) ?? "");
    const people = (name: string) => get(name).split(",").map((value) => value.trim()).filter(Boolean);
    const target = get("target");
    if (kind === "gmail_send" || kind === "gmail_reply") {
      onSave({ kind, to: people("to"), subject: get("subject"), body: get("body"), target: target || null });
      return;
    }
    const notifications = get("notifications") === "all" ? "all" : "none";
    if (kind === "calendar_cancel") { onSave({ kind, target, notifications }); return; }
    onSave({ kind, target: target || null, title: get("title"), description: get("description"),
      start: get("start"), end: get("end"), zone: get("zone"), attendees: people("attendees"), notifications });
  }
  return (
    <form className="mt-3 space-y-2 rounded border p-3 text-sm" onSubmit={submit}>
      <label className="block">Action
        <select className={field} value={kind} disabled={editing} onChange={(event) => setKind(event.target.value as Kind)}>
          {kinds.map((entry) => <option key={entry} value={entry}>{labels[entry]}</option>)}
        </select>
      </label>
      <div key={kind} className="space-y-2">
        {["gmail_reply", "calendar_update", "calendar_cancel"].includes(kind) &&
          <label className="block">{mail ? "Source message ID" : "Target event ID"}<input className={field}
            name="target" required maxLength={160} defaultValue={defaults.target} /></label>}
        {mail ? <>
          <label className="block">To (comma-separated)<input name="to" className={field} required defaultValue={defaults.to} /></label>
          <label className="block">Subject<input name="subject" className={field} required maxLength={160} defaultValue={defaults.subject} /></label>
          <label className="block">Message body<textarea name="body" className={field} rows={5} required maxLength={4000} defaultValue={defaults.body} /></label>
        </> : <>
          {kind !== "calendar_cancel" && <>
            <label className="block">Event title<input name="title" className={field} required maxLength={160} defaultValue={defaults.title} /></label>
            <label className="block">Description<textarea name="description" className={field} rows={3} maxLength={2000} defaultValue={defaults.description} /></label>
            <label className="block">Start (ISO with offset)<input name="start" className={field} required placeholder="2026-12-16T10:00:00+05:30" defaultValue={defaults.start} /></label>
            <label className="block">End (ISO with offset)<input name="end" className={field} required placeholder="2026-12-16T10:30:00+05:30" defaultValue={defaults.end} /></label>
            <label className="block">IANA time zone<input name="zone" className={field} required maxLength={64} defaultValue={defaults.zone ?? "UTC"} /></label>
            {kind === "calendar_create" && <label className="block">Attendees (comma-separated)<input name="attendees" className={field} defaultValue={defaults.attendees} /></label>}
          </>}
          <label className="block">Guest notifications<select name="notifications" className={field} defaultValue={defaults.notifications ?? "all"}>
            <option value="all">All guests</option><option value="none">None requested</option>
          </select></label>
        </>}
      </div>
      <button type="submit" disabled={busy} className="font-semibold underline">{editing ? "Save edit for review" : "Stage proposal"}</button>
    </form>
  );
}

function Preview({ row, email }: { row: Entry; email: string }) {
  const payload = row.payload;
  if (!payload) return null;
  const { action, event, thread } = payload;
  return (
    <div className="mt-2 space-y-2 break-words text-sm">
      {"to" in action ? <>
        <p>From {email}</p><p>To {action.to.join(", ")}</p>
        {action.target && <p>Reply to {action.target}{thread ? ` in thread ${thread}` : ""}</p>}
        <p className="font-medium">{action.subject}</p>
        <p className="whitespace-pre-wrap rounded bg-slate-50 p-2">{action.body}</p>
      </> : <>
        <p>Primary calendar for {email}</p>
        {action.target && <p>Event {action.target}</p>}
        <p>{action.notifications === "all" ? "Notify all guests" : "No guest notifications requested"}</p>
        {event && <div className="rounded bg-slate-50 p-2">
          <p><strong>{action.kind === "calendar_cancel" ? "Event to cancel" : "Before"}</strong></p>
          <p>{event.title} · {event.start} to {event.end} · {event.zone}</p>
          <p>Attendees {event.attendees.join(", ") || "none"}</p>
          {event.description && <p className="whitespace-pre-wrap">{event.description}</p>}
        </div>}
        {action.kind !== "calendar_cancel" && <>
          <p><strong>{action.kind === "calendar_update" ? "After" : "New event"}</strong></p>
          <p>{action.title} · {action.start} to {action.end} · {action.zone}</p>
          <p>Attendees {(action.kind === "calendar_update" ? event?.attendees : action.attendees)?.join(", ") || "none"}</p>
          {action.description && <p className="whitespace-pre-wrap">{action.description}</p>}
        </>}
      </>}
    </div>
  );
}

export function ApprovalPanel({ csrfToken, signal, email, onSessionEnded, seedDraft }: {
  csrfToken: string; signal: AbortSignal; email: string;
  onSessionEnded: () => void; seedDraft: { serial: number; draft: Draft } | null;
}) {
  const [rows, setRows] = useState<Entry[] | null>(null);
  const [availability, setAvailability] = useState<"loading" | "disabled" | "ready">("loading");
  const [pendingOnly, setPendingOnly] = useState(false);
  const [form, setForm] = useState(false);
  const [usedSeed, setUsedSeed] = useState(0);
  const [staged, setStaged] = useState<Action[]>([]);
  const [edit, setEdit] = useState("");
  const [confirm, setConfirm] = useState("");
  const [failure, setFailure] = useState("");
  const [busy, setBusy] = useState(false);
  const incoming = seedDraft && seedDraft.serial !== usedSeed ? seedDraft : null;

  const call = useCallback(async (path = "", data?: object, local?: AbortSignal) => {
    const combined = [signal, AbortSignal.timeout(17_000)];
    if (local) combined.push(local);
    const response = await fetch(APPROVALS + path, {
      method: data ? "POST" : "GET", cache: "no-store", redirect: "error",
      headers: data ? { "Content-Type": "application/json", "X-CSRF-Token": csrfToken } : undefined,
      body: data ? JSON.stringify(data) : undefined, signal: AbortSignal.any(combined),
    });
    if (response.status === 401 && !signal.aborted && !local?.aborted) onSessionEnded();
    return { response, data: await response.json() as unknown };
  }, [csrfToken, onSessionEnded, signal]);

  const reload = useCallback((local?: AbortSignal) =>
    call("", undefined, local).then((result) => {
      if (signal.aborted || local?.aborted) return;
      const fresh = result.response.ok ? approvals(result.data) : null;
      if (fresh) { setRows(fresh); setAvailability("ready"); setFailure(""); }
      else if (result.data && typeof result.data === "object" &&
        "code" in result.data && result.data.code === "approvals_disabled") {
        setRows(null);
        setAvailability("disabled");
      }
      else setFailure("unavailable");
    }).catch(() => {
      if (!signal.aborted && !local?.aborted) setFailure("unavailable");
    }), [call, signal]);

  useEffect(() => {
    const controller = new AbortController();
    void reload(controller.signal);
    return () => controller.abort();
  }, [reload]);

  async function mutate(path: string, data: object) {
    if (busy || signal.aborted) return;
    setBusy(true);
    setFailure("");
    try {
      const result = await call(path, data);
      if (signal.aborted) return;
      const updated = path ? approval(result.data) : approvals(result.data);
      if (!result.response.ok || !updated) {
        const error = result.data;
        setFailure(typeof error === "object" && error && "code" in error && typeof error.code === "string" ? error.code : "unavailable");
        return;
      }
      if (!path) {
        setStaged([]);
        setForm(false);
      }
      setRows((previous) => {
        const changed = Array.isArray(updated) ? updated : [updated];
        const remaining = (previous ?? []).filter((row) => !changed.some((entry) => entry.id === row.id));
        return [...changed, ...remaining].slice(0, 25);
      });
      setEdit("");
      setConfirm("");
      await reload();
    } catch {
      if (!signal.aborted) setFailure("unavailable");
    } finally {
      if (!signal.aborted) setBusy(false);
    }
  }

  if (rows === null) return <section className="dashboard-section" aria-labelledby="approval-state-heading">
    <h2 id="approval-state-heading">Approval inbox</h2>
    {failure ? <p role="status">Approvals are temporarily unavailable.{" "}
      <button type="button" className="underline" onClick={() => void reload()}>Retry approvals</button></p> :
      <p role="status">{availability === "disabled" ? "Approvals are unavailable for this account." : "Loading approvals…"}</p>}
  </section>;
  const update = (row: Entry, decision: string, action?: Action) => void mutate(
    `/${row.id}/decision`, { decision, digest: row.digest, version: row.version, action, confirm: decision === "approve" },
  );
  const actionable = (row: Entry) => row.status === "pending" || row.status === "checking";
  const visibleRows = pendingOnly ? rows.filter(actionable) :
    [...rows].sort((first, second) => Number(actionable(second)) - Number(actionable(first)));
  return (
    <section className="mt-8 rounded-2xl border border-slate-200 bg-white p-6" aria-labelledby="approval-heading">
      <h2 id="approval-heading" className="text-xl font-semibold">Workspace approvals</h2>
      <div className="mt-3 flex flex-wrap gap-4 text-sm">
        <button type="button" className="underline" onClick={() => setForm(!form)}>Prepare proposal</button>
        <button type="button" className="underline" disabled={busy} onClick={() => void reload()}>Refresh approval status</button>
        <label><input type="checkbox" checked={pendingOnly} onChange={(event) => setPendingOnly(event.target.checked)} /> Pending only</label>
      </div>
      {failure && <p className="mt-3 text-red-700" role="alert">{Object.hasOwn(help, failure) ? help[failure] : "Could not complete the approval request. Refresh before retrying."}</p>}
      {busy && <p role="status">Processing approval…</p>}
      {(form || incoming) && <Editor key={incoming?.serial ?? "new"} draft={incoming?.draft ?? { kind: "gmail_send" }}
        busy={busy} onSave={(action) => {
          if (incoming) setUsedSeed(incoming.serial);
          const service = action.kind.split("_")[0];
          setStaged((prior) => [...prior.filter((item) => item.kind.split("_")[0] !== service), action]);
          setForm(false);
        }} />}
      {staged.length > 0 && <div className="mt-3 text-sm">
        <p>Staged {staged.map((action) => labels[action.kind]).join(" and ")}. Each action will have its own decision.</p>
        <button type="button" disabled={busy} className="mr-4 underline"
          onClick={() => void mutate("", { actions: staged })}>Submit for review</button>
        <button type="button" className="underline" onClick={() => setStaged([])}>Clear staged proposals</button>
      </div>}
      {visibleRows.length === 0 && <p className="mt-3 text-sm">{pendingOnly ? "No pending approvals." : "No approval records."}</p>}
      {visibleRows.map((row) => <article key={row.id} className="mt-4 rounded border p-4">
        <h3 className="font-semibold">{labels[row.kind as Kind]} · {row.status}{row.mode === "demo" ? " · Demo" : ""}</h3>
        <p className="text-sm">Version {row.version} · Expires {new Date(row.expires_at).toLocaleString()} · Run {row.run_id}</p>
        {row.reason && <p className="text-sm">Status detail {row.reason.replaceAll("_", " ")}</p>}
        <Preview row={row} email={email} />
        {row.status === "pending" && row.payload && <div className="mt-3 space-y-2 text-sm">
          <label className="block"><input type="checkbox" checked={confirm === `${row.id}:${row.version}`}
            onChange={(event) => setConfirm(event.target.checked ? `${row.id}:${row.version}` : "")} /> I approve this exact version</label>
          <div className="flex gap-4">
            <button type="button" className="underline" disabled={busy || confirm !== `${row.id}:${row.version}`}
              onClick={() => update(row, "approve")}>Approve and execute</button>
            <button type="button" className="underline" disabled={busy} onClick={() => { setConfirm(""); setEdit(row.id); }}>Edit</button>
            <button type="button" className="underline" disabled={busy} onClick={() => update(row, "reject")}>Reject</button>
          </div>
          {edit === row.id && <Editor key={row.version} editing draft={seed(row.payload.action)}
            busy={busy} onSave={(action) => update(row, "edit", action)} />}
        </div>}
        {row.status === "checking" && <button type="button" className="underline"
          disabled={busy} onClick={() => update(row, "reject")}>Reject before dispatch</button>}
        {row.status === "uncertain" && <div className="mt-3 text-sm">
          <p>Check the provider before preparing a replacement.</p>
          {row.payload && <button type="button" className="underline" disabled={busy}
            onClick={() => update(row, "reconcile")}>Check provider evidence</button>}
        </div>}
      </article>)}
    </section>
  );
}
