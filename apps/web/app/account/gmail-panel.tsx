"use client";

import { useEffect, useRef, useState } from "react";

import { GMAIL, gmailResult, type GmailAction } from "./gmail-contract";
import type { Draft } from "./approval-panel";

const notes: Record<string, string> = {
  reply_needed: "Possible reply needed",
  awaiting_reply: "Possible follow-up on your last sent message",
  review: "Review manually. Message direction or intent is uncertain.",
};

const failures: Record<string, string> = {
  reconnect: "Gmail access expired or was revoked. Reconnect through Google Workspace.",
  insufficient: "Grant Gmail read access in Google Workspace, then try again.",
  forbidden: "Google denied this read. Check permissions or contact your Workspace administrator.",
  not_found: "This message is unavailable in your connected mailbox.",
  rate_limited: "Too many Gmail requests. Wait before trying again.",
  invalid_command: "Search with letters, numbers, spaces and hyphens.",
  timeout: "Gmail took too long to respond. Try again.",
  response_too_large: "This Gmail response exceeded the size limit. Try a narrower search.",
};

export function GmailPanel({ csrfToken, signal, onSessionEnded, onReconnect, onPlanMeeting, onStageApproval }: {
  csrfToken: string;
  signal: AbortSignal;
  onSessionEnded: () => void;
  onReconnect: () => void;
  onPlanMeeting?: (messageId: string) => void;
  onStageApproval?: (draft: Draft) => void;
}) {
  const [query, setQuery] = useState("");
  const [result, setResult] = useState<ReturnType<typeof gmailResult>>(null);
  const [lastAction, setLastAction] = useState<GmailAction | null>(null);
  const [error, setError] = useState("");
  const [shouldReconnect, setShouldReconnect] = useState(false);
  const [busy, setBusy] = useState(false);
  const pending = useRef<AbortController | null>(null);
  useEffect(() => () => pending.current?.abort(), []);

  async function run(action: GmailAction, target?: string) {
    if (pending.current || signal.aborted) return;
    const local = new AbortController();
    pending.current = local;
    const ended = () => signal.aborted || local.signal.aborted;
    setBusy(true);
    setResult(null);
    setLastAction(action);
    setError("");
    setShouldReconnect(false);
    try {
      const response = await fetch(GMAIL, {
        method: "POST",
        headers: { "Content-Type": "application/json", "X-CSRF-Token": csrfToken },
        body: JSON.stringify({ action, target, query: action === "search" ? query.trim() : undefined }),
        cache: "no-store",
        redirect: "error",
        signal: AbortSignal.any([signal, local.signal, AbortSignal.timeout(17_000)]),
      });
      if (ended()) return;
      if (response.status === 401) {
        onSessionEnded();
        return;
      }
      const payload: unknown = await response.json();
      if (ended()) return;
      if (response.ok) {
        const value = gmailResult(payload);
        if (value) {
          setResult(value);
          return;
        }
      } else if (typeof payload === "object" && payload && "code" in payload &&
          typeof payload.code === "string" && Object.hasOwn(failures, payload.code)) {
        setError(failures[payload.code]);
        setShouldReconnect(payload.code === "reconnect" || payload.code === "insufficient");
        return;
      }
      setError("Gmail could not complete this request. Try again.");
    } catch {
      if (!ended()) setError("Gmail could not complete this request. Try again.");
    } finally {
      pending.current = null;
      if (!ended()) setBusy(false);
    }
  }

  return (
    <section aria-labelledby="gmail-heading" className="mt-6 border-t border-slate-200 pt-5">
      <h3 id="gmail-heading" className="font-semibold">Gmail follow-ups</h3>
      <p className="mt-1 text-sm">Review excerpts and suggested follow-ups from the last 30 days. Drafts stay here for review.</p>
      <div className="mt-3 flex flex-wrap gap-4">
        <button disabled={busy} type="button" className="underline" onClick={() => void run("unread")}>Summarize unread</button>
        <button disabled={busy} type="button" className="underline" onClick={() => void run("follow_ups")}>Find follow-ups</button>
      </div>
      <form className="mt-3 flex flex-wrap items-end gap-2" onSubmit={(event) => { event.preventDefault(); void run("search"); }}>
        <label className="text-sm">Search mailbox
          <input className="block rounded border border-slate-400 px-2 py-1" type="text"
            value={query} onChange={(event) => setQuery(event.target.value)} required maxLength={80} />
        </label>
        <button disabled={busy} className="underline" type="submit">Search</button>
      </form>
      {busy && <p className="mt-3" role="status">Reading Gmail…</p>}
      {error && <p className="mt-3 text-red-700" role="alert">{error}</p>}
      {shouldReconnect && <button type="button" className="mt-2 underline" onClick={onReconnect}>Reconnect Gmail read access</button>}
      {result && (
        <>
          {result.items.length > 0 && (lastAction === "thread" || lastAction === "unread") && (
            <h4 className="mt-4 font-medium">{lastAction === "thread" ? "Thread summary" : "Unread summary"}</h4>
          )}
          {result.partial && <p className="mt-3" role="status">Results are limited. More messages may exist or have been omitted by Google.</p>}
          {result.items.length === 0 && <p className="mt-3" role="status">No matching messages in the checked results.</p>}
          <ul className="mt-3 space-y-3">
            {result.items.map((item) => (
              <li className="break-words rounded border border-slate-200 p-3" key={item.message_id}>
                <p className="font-semibold">{item.subject || "(No subject)"}</p>
                <p className="text-sm">
                  {item.direction === "unknown" ? "Direction uncertain" : item.direction}
                  {item.important ? " · Marked important" : ""}
                  {item.unread ? " · Unread" : ""}
                  {item.timestamp && <> · <time dateTime={item.timestamp}>{new Date(item.timestamp).toLocaleString()}</time></>}
                </p>
                {item.excerpt && <p className="mt-2 text-sm">{item.excerpt}</p>}
                {notes[item.recommendation] && <p className="mt-2 text-sm font-medium">{notes[item.recommendation]}</p>}
                <div className="mt-2 flex flex-wrap gap-3 text-sm">
                  <button disabled={busy} type="button" className="underline" onClick={() => void run("message", item.message_id)}>Read message</button>
                  {onPlanMeeting && item.direction === "inbound" && <button disabled={busy} type="button"
                    className="underline" onClick={() => onPlanMeeting(item.message_id)}>Plan a meeting</button>}
                  {item.thread_id && (
                    <>
                      <button disabled={busy} type="button" className="underline" onClick={() => void run("thread", item.thread_id ?? undefined)}>Summarize thread</button>
                      <button disabled={busy} type="button" className="underline" onClick={() => void run("draft", item.thread_id ?? undefined)}>Draft reply locally</button>
                    </>
                  )}
                </div>
              </li>
            ))}
          </ul>
          {result.draft && <label className="mt-3 block text-sm">Suggested reply
            <textarea readOnly rows={6} value={result.draft} className="block w-full rounded border border-slate-400 p-2" />
          </label>}
          {result.draft && onStageApproval && (() => {
            const source = [...result.items].reverse().find((item) => item.direction === "inbound");
            if (!source) return null;
            const draft = result.draft ?? "";
            return <button type="button" className="mt-2 underline" onClick={() => onStageApproval({
              kind: "gmail_reply", values: { target: source.message_id,
                subject: /^re: /i.test(source.subject) ? source.subject : `Re: ${source.subject}`,
                body: draft.split("\n\n").slice(1).join("\n\n") },
            })}>Prepare reply for approval</button>;
          })()}
          {lastAction === "draft" && !result.draft && (
            <p className="mt-3" role="status">A reply suggestion needs a clearly identified latest incoming message.</p>
          )}
        </>
      )}
    </section>
  );
}
