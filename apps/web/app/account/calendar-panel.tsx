"use client";

import { useEffect, useRef, useState } from "react";

import { CALENDAR, calendarResult, type CalendarAction } from "./calendar-contract";
import type { Draft } from "./approval-panel";

const errors: Record<string, string> = {
  insufficient: "Grant Calendar event read access through Google Workspace.",
  reconnect: "Reconnect your Google Workspace grant.",
  calendar_availability_required: "Connect Calendar availability before checking meeting slots.",
  gmail_read_required: "Enable Gmail workflows and grant Gmail read access.",
  calendar_unavailable: "Google could not verify availability for this calendar.",
  ambiguous_time: "Choose a local time that exists once in the selected time zone.",
  invalid_command: "Check the date, time zone and meeting duration.",
  forbidden: "Google denied the read. Check the Workspace permission and administrator settings.",
  not_found: "The item is unavailable in your connected Google account.",
  rate_limited: "Too many calendar requests. Wait before trying again.",
};

const actions: ReadonlyArray<[CalendarAction, string]> = [
  ["day", "Daily agenda"], ["week", "Weekly agenda"], ["upcoming", "Upcoming meetings"],
  ["availability", "Show busy times"], ["conflicts", "Check conflicts"],
  ["slots", "Find meeting slots"], ["proposal", "Draft meeting proposal"],
];

export function CalendarPanel({ csrfToken, signal, emailTarget, onReconnect, onSessionEnded, onStageApproval }: {
  csrfToken: string;
  signal: AbortSignal;
  emailTarget: string | null;
  onReconnect: () => void;
  onSessionEnded: () => void;
  onStageApproval?: (draft: Draft) => void;
}) {
  const [day, setDay] = useState("");
  const [zone, setZone] = useState("UTC");
  const [start, setStart] = useState("09:00");
  const [minutes, setMinutes] = useState("30");
  const [confirmed, setConfirmed] = useState(false);
  const [result, setResult] = useState<ReturnType<typeof calendarResult>>(null);
  const [failure, setFailure] = useState("");
  const [busy, setBusy] = useState(false);
  const pending = useRef<AbortController | null>(null);
  useEffect(() => () => pending.current?.abort(), []);

  async function run(action: CalendarAction, id?: string) {
    if (pending.current || signal.aborted) return;
    if (action !== "event" && !day) {
      setResult(null);
      setFailure("choose_date");
      return;
    }
    const local = new AbortController();
    const active = () => !local.signal.aborted && !signal.aborted;
    pending.current = local;
    setBusy(true);
    setResult(null);
    setFailure("");
    try {
      const response = await fetch(CALENDAR, {
        method: "POST", cache: "no-store", redirect: "error",
        headers: { "Content-Type": "application/json", "X-CSRF-Token": csrfToken },
        signal: AbortSignal.any([signal, local.signal, AbortSignal.timeout(17_000)]),
        body: JSON.stringify({
          action, zone, minutes: Number(minutes), day: action === "event" ? undefined : day,
          start: action === "conflicts" ? start : undefined,
          target: action === "email_proposal" ? emailTarget : id,
          confirm_window: action === "email_proposal" && confirmed,
        }),
      });
      if (!active()) return;
      if (response.status === 401) { onSessionEnded(); return; }
      const payload: unknown = await response.json();
      if (!active()) return;
      if (response.ok) {
        const value = calendarResult(payload);
        if (value) { setResult(value); return; }
      }
      setFailure(typeof payload === "object" && payload && "code" in payload &&
        typeof payload.code === "string" ? payload.code : "unavailable");
    } catch {
      if (active()) setFailure("unavailable");
    } finally {
      pending.current = null;
      if (active()) setBusy(false);
    }
  }

  return (
    <section className="mt-6 border-t border-slate-200 pt-5" aria-labelledby="calendar-heading">
      <h3 id="calendar-heading" tabIndex={-1} className="font-semibold">Calendar agent</h3>
      <p className="mt-1 text-sm">Review your primary calendar and draft proposals for you to share.</p>
      <div className="mt-3 grid gap-3 text-sm sm:grid-cols-2">
        <label>Date<input className="block rounded border px-2 py-1" type="date" value={day} onChange={(event) => setDay(event.target.value)} /></label>
        <div>
          <label>Time zone<input className="block rounded border px-2 py-1" value={zone} maxLength={64} onChange={(event) => setZone(event.target.value)} /></label>
          <button type="button" className="underline" onClick={() => setZone(Intl.DateTimeFormat().resolvedOptions().timeZone)}>Use my time zone</button>
        </div>
        <label>Conflict check start<input className="block rounded border px-2 py-1" type="time" value={start} onChange={(event) => setStart(event.target.value)} /></label>
        <label>Meeting minutes<input className="block rounded border px-2 py-1" type="number" min={15} max={120} value={minutes} onChange={(event) => setMinutes(event.target.value)} /></label>
      </div>
      <div className="mt-4 flex flex-wrap gap-3 text-sm">
        {actions.map(([action, label]) => <button key={action} disabled={busy} type="button" className="underline" onClick={() => void run(action)}>{label}</button>)}
      </div>
      {emailTarget && <div className="mt-4 rounded border p-3 text-sm">
        <p>A Gmail message is selected for this proposal.</p>
        <label className="my-2 block"><input type="checkbox" checked={confirmed} onChange={(event) => setConfirmed(event.target.checked)} /> Use my selected date and duration</label>
        <button disabled={busy} type="button" className="underline" onClick={() => void run("email_proposal")}>Draft reply with available times</button>
      </div>}
      {busy && <p className="mt-3" role="status">Checking Calendar…</p>}
      {failure && <p className="mt-3 text-red-700" role="alert">{failure === "choose_date" ? "Choose a date first." :
        Object.hasOwn(errors, failure) ? errors[failure] : "Calendar could not complete the request. Try again."}</p>}
      {["reconnect", "insufficient"].includes(failure) &&
        <button type="button" className="underline" onClick={onReconnect}>Reconnect Calendar event read access</button>}
      {result && <div className="mt-4 space-y-2 text-sm">
        {result.partial && <p role="status">Calendar returned partial event evidence.</p>}
        {result.notice === "confirm_email_window" && <p role="status">Confirm the date and duration. The message did not specify one clear match for the selected date.</p>}
        {result.notice === "no_proven_slot" && <p role="status">No meeting slot could be verified for this date.</p>}
        {result.conflict && <p role="status">{{ busy: "A calendar conflict was found.", clear: "Google verified this interval was free.", unknown: "Availability could not be verified." }[result.conflict]}</p>}
        {result.events.length === 0 && !result.notice && <p>No events in the checked results.</p>}
        <ul className="space-y-2">{result.events.map((item) => (
          <li key={item.id} className="break-words rounded border p-2">
            <strong>{item.title || "(Untitled event)"}</strong>
            <p>{item.all_day ? `All day · ${item.date_start} to ${item.date_end} (exclusive)` : `${item.start} to ${item.end}`}</p>
            <button type="button" className="underline" onClick={() => void run("event", item.id)}>View event</button>
            {onStageApproval && !item.all_day && !item.recurring && <>
              <button className="ml-3 underline" type="button" onClick={() => onStageApproval({
                kind: "calendar_update", values: { target: item.id, title: item.title, start: item.start, end: item.end, zone },
              })}>Prepare event update</button>
              <button className="ml-3 underline" type="button" onClick={() => onStageApproval({
                kind: "calendar_cancel", values: { target: item.id },
              })}>Prepare cancellation</button>
            </>}
          </li>
        ))}</ul>
        {result.busy.length > 0 && <div><strong>Known busy times</strong><ul>{result.busy.map((item) => <li key={item.start}>{item.start} to {item.end}</li>)}</ul></div>}
        {result.slots.length > 0 && <div><strong>Suggested times on your calendar</strong><ul>{result.slots.map((item) => <li key={item.start}>{item.start} to {item.end}</li>)}</ul></div>}
        {result.proposal && <label className="block">Local proposal<textarea className="block w-full rounded border p-2" key={result.proposal} defaultValue={result.proposal} rows={4} /></label>}
        {onStageApproval && result.slots[0] && <button type="button" className="underline"
          onClick={() => onStageApproval({ kind: "calendar_create", values: { start: result.slots[0].start, end: result.slots[0].end, zone } })}>
          Prepare invitation for approval
        </button>}
        {onStageApproval && result.source_message_id && result.proposal && <button type="button" className="ml-3 underline"
          onClick={() => onStageApproval({ kind: "gmail_reply", values: { target: result.source_message_id ?? "", body: result.proposal ?? "" } })}>
          Prepare Gmail reply for approval
        </button>}
      </div>}
    </section>
  );
}
