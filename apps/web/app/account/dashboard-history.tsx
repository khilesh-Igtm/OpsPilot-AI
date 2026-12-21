"use client";

import { useEffect, useState } from "react";

type Source = "workspace" | "agent" | "approval";
type Execution = {
  id: string; source: Source; workflow: string; status: string; mode: string;
  created_at: string; updated_at: string; duration_ms: number | null;
};
type Audit = { id: string; execution_id: string; source: Source; event: string; created_at: string; version: number | null };
type Overview = { retained_executions: number; pending_approvals: number; completed: number; recent: Execution[] };
type Page<T> = { items: T[]; next_offset: number | null };
type Detail = { execution: Execution; failure: string | null; tools: { name: string; status: string }[]; audit: Audit[] };
type Load<T> = { status: "loading" } | { status: "error" } | { status: "ready"; value: T };
type Access = { signal: AbortSignal; onSessionEnded: () => void };

function useDashboard<T>(path: string | null, { signal, onSessionEnded }: Access, revision: number): Load<T> {
  const [result, setResult] = useState<{ key: string; value: Load<T> } | null>(null);
  const key = `${path}#${revision}`;
  useEffect(() => {
    if (path === null) return;
    const local = new AbortController();
    const active = AbortSignal.any([signal, local.signal]);
    void fetch(`/api/v1/dashboard${path}`, {
      cache: "no-store", signal: AbortSignal.any([active, AbortSignal.timeout(8000)]),
    }).then(async (response) => {
      if (active.aborted) return;
      if (response.status === 401) { onSessionEnded(); return; }
      if (!response.ok) throw new Error("History unavailable");
      const value = await response.json() as T;
      if (!active.aborted) setResult({ key, value: { status: "ready", value } });
    }).catch(() => {
      if (!active.aborted) setResult({ key, value: { status: "error" } });
    });
    return () => local.abort();
  }, [key, path, signal, onSessionEnded]);
  return result?.key === key ? result.value : { status: "loading" };
}

const label = (value: string) => value.replaceAll("_", " ");
const date = (value: string) => new Date(value).toLocaleString(undefined, { dateStyle: "medium", timeStyle: "short" });
const duration = (value: number | null) => value === null ? "—" : value < 1000 ? `${value} ms` :
  value < 60_000 ? `${(value / 1000).toFixed(1)} s` : `${(value / 60_000).toFixed(1)} min`;
const button = "rounded-lg border border-slate-300 bg-white px-3 py-2 font-semibold text-sm hover:bg-teal-50 disabled:opacity-40";
const workflows = ["agent_tools", "gmail_unread", "gmail_search", "gmail_message", "gmail_thread",
  "gmail_follow_ups", "gmail_draft", "gmail_send", "gmail_reply", "calendar_day", "calendar_week",
  "calendar_upcoming", "calendar_event", "calendar_availability", "calendar_conflicts", "calendar_slots",
  "calendar_proposal", "calendar_email_proposal", "calendar_create", "calendar_update", "calendar_cancel"];

function State({ status, retry }: { status: "loading" | "error"; retry: () => void }) {
  return status === "loading" ? <p role="status" className="dashboard-muted">Loading activity…</p> :
    <div role="alert" className="dashboard-muted">Activity is temporarily unavailable.{" "}
      <button className={button} type="button" onClick={retry}>Retry</button></div>;
}

function Badge({ status }: { status: string }) {
  const tone = status === "succeeded" ? "bg-emerald-100 text-emerald-900" :
    ["failed", "rejected"].includes(status) ? "bg-rose-100 text-rose-900" :
    ["checking", "pending", "running", "dispatching", "uncertain"].includes(status) ?
      "bg-amber-100 text-amber-950" : "bg-slate-100 text-slate-800";
  return <span className={`rounded-full px-2.5 py-1 text-xs font-semibold capitalize ${tone}`}>{label(status)}</span>;
}

function ExecutionTable({ items, open }: { items: Execution[]; open: (item: Pick<Execution, "id" | "source">) => void }) {
  if (!items.length) return <p className="dashboard-muted">No executions match this view.</p>;
  return <div className="overflow-x-auto"><table className="dashboard-table">
    <thead><tr><th scope="col">Workflow</th><th scope="col">Status</th><th scope="col">Started</th><th scope="col">Elapsed</th></tr></thead>
    <tbody>{items.map((item) => <tr key={`${item.source}:${item.id}`}>
      <th scope="row"><button type="button" className="font-semibold capitalize text-teal-800 underline underline-offset-4"
        onClick={() => open(item)}>{label(item.workflow)}</button>{item.mode === "demo" && <small className="ml-2">Demo</small>}</th>
      <td><Badge status={item.status} /></td><td><time dateTime={item.created_at}>{date(item.created_at)}</time></td>
      <td>{duration(item.duration_ms)}</td>
    </tr>)}</tbody>
  </table></div>;
}

export function DashboardHistory({ access, children }: { access: Access; children: React.ReactNode }) {
  const [revision, setRevision] = useState(0);
  const retry = () => setRevision((value) => value + 1);
  useEffect(() => {
    const refresh = () => setRevision((value) => value + 1);
    window.addEventListener("hashchange", refresh);
    return () => window.removeEventListener("hashchange", refresh);
  }, []);
  const [source, setSource] = useState("");
  const [status, setStatus] = useState("");
  const [workflow, setWorkflow] = useState("");
  const [offset, setOffset] = useState(0);
  const [auditOffset, setAuditOffset] = useState(0);
  const [selected, setSelected] = useState<Pick<Execution, "id" | "source"> | null>(null);
  const overview = useDashboard<Overview>("", access, revision);
  const query = new URLSearchParams({ offset: String(offset) });
  if (source) query.set("source", source);
  if (status) query.set("status", status);
  if (workflow) query.set("workflow", workflow);
  const history = useDashboard<Page<Execution>>(`/executions?${query}`, access, revision);
  const audit = useDashboard<Page<Audit>>(`/audit?offset=${auditOffset}`, access, revision);
  const detail = useDashboard<Detail>(selected ? `/executions/${selected.source}/${selected.id}` : null, access, revision);
  const open = (item: Pick<Execution, "id" | "source">) => {
    setSelected(item);
    requestAnimationFrame(() => document.getElementById("execution-detail")?.focus());
  };
  return <>
    <section id="overview" className="dashboard-section" aria-labelledby="overview-title">
      <header className="flex items-center justify-between gap-4">
        <div><h2 id="overview-title">Overview</h2><p className="dashboard-muted">Recent work and decisions across your connected services.</p></div>
        <button className={button} type="button" onClick={retry}>Refresh</button>
      </header>
      {overview.status === "ready" ? <>
        <dl className="dashboard-metrics">{([
          ["Retained executions", overview.value.retained_executions],
          ["Pending approvals", overview.value.pending_approvals],
          ["Completed", overview.value.completed],
        ] as const).map(([title, value]) => <div key={title}><dt>{title}</dt><dd>{value}</dd></div>)}</dl>
        <h3 className="mt-5 mb-2 font-semibold">Recent activity</h3>
        <ExecutionTable items={overview.value.recent} open={open} />
      </> : <State status={overview.status} retry={retry} />}
    </section>
    {children}
    <section id="history" className="dashboard-section" aria-labelledby="history-title">
      <h2 id="history-title">Execution history</h2>
      <div className="my-4 flex flex-wrap gap-4">
        <label>Source <select className={button} value={source} onChange={(event) => { setSource(event.target.value); setOffset(0); }}>
          <option value="">All sources</option><option value="workspace">Workspace reads</option>
          <option value="approval">Approvals</option><option value="agent">Agent runs</option>
        </select></label>
        <label>Status <select className={button} value={status} onChange={(event) => { setStatus(event.target.value); setOffset(0); }}>
          <option value="">All statuses</option>{["ready", "running", "pending", "checking", "dispatching", "succeeded", "failed", "uncertain", "rejected", "expired"]
            .map((name) => <option key={name} value={name}>{label(name)}</option>)}
        </select></label>
        <label>Workflow <select className={button} value={workflow} onChange={(event) => { setWorkflow(event.target.value); setOffset(0); }}>
          <option value="">All workflows</option>{workflows.map((name) =>
            <option key={name} value={name}>{label(name)}</option>)}
        </select></label>
      </div>
      {history.status === "ready" ? <>
        <ExecutionTable items={history.value.items} open={open} />
        <Pagination offset={offset} next={history.value.next_offset} setOffset={setOffset} scope="history" />
      </> : <State status={history.status} retry={retry} />}
      {selected && <div id="execution-detail" tabIndex={-1} className="mt-5 rounded-xl bg-slate-50 p-4 focus:ring-2 focus:ring-teal-700">
        <div className="flex items-center justify-between"><h3 className="font-semibold">Execution details</h3>
          <button className={button} type="button" onClick={() => setSelected(null)}>Close details</button></div>
        {detail.status === "ready" ? <>
          <p className="my-2 capitalize">{label(detail.value.execution.workflow)} · <Badge status={detail.value.execution.status} /></p>
          <p className="dashboard-muted">Recorded <time dateTime={detail.value.execution.updated_at}>{date(detail.value.execution.updated_at)}</time></p>
          {detail.value.failure && <p className="my-2 text-rose-800">Failure detail: {label(detail.value.failure)}</p>}
          <h4 className="mt-3 font-semibold">Tool calls</h4>
          {detail.value.tools.length ? <ul className="list-disc pl-5">{detail.value.tools.map((tool, index) =>
            <li key={`${tool.name}:${index}`}>{label(tool.name)} · {label(tool.status)}</li>)}</ul> :
            <p className="dashboard-muted">No tool calls recorded.</p>}
          <h4 className="mt-3 font-semibold">Activity events</h4>
          <Events items={detail.value.audit} />
        </> : <State status={detail.status} retry={retry} />}
      </div>}
    </section>
    <section id="audit" className="dashboard-section" aria-labelledby="audit-title">
      <h2 id="audit-title">Audit log</h2>
      <p className="dashboard-muted">Workspace outcomes, completed agent runs and approval decisions from the last seven days.</p>
      {audit.status === "ready" ? <><Events items={audit.value.items} open={open} />
        <Pagination offset={auditOffset} next={audit.value.next_offset} setOffset={setAuditOffset} scope="audit" /></> :
        <State status={audit.status} retry={retry} />}
    </section>
  </>;
}

function Events({ items, open }: { items: Audit[]; open?: (item: Pick<Execution, "id" | "source">) => void }) {
  if (!items.length) return <p className="dashboard-muted">No audit events in this view.</p>;
  return <ul className="my-2 divide-y divide-slate-200">{items.map((item) =>
    <li key={`${item.source}:${item.id}`} className="flex flex-wrap items-center justify-between gap-2 py-2 text-sm">
      <span className="capitalize">{item.source} · {label(item.event)}{item.version ? ` · Version ${item.version}` : ""}</span>
      <time dateTime={item.created_at} className="dashboard-muted">{date(item.created_at)}</time>
      {open && <button type="button" className="font-semibold text-teal-800 underline"
        onClick={() => open({ id: item.execution_id, source: item.source })}>View execution</button>}
    </li>)}</ul>;
}

function Pagination({ offset, next, setOffset, scope }: { offset: number; next: number | null; setOffset: (offset: number) => void; scope: string }) {
  return <nav aria-label={`${scope} pagination`} className="mt-4 flex items-center gap-3">
    <button className={button} type="button" disabled={!offset} onClick={() => setOffset(Math.max(0, offset - 20))}>Previous</button>
    <span className="dashboard-muted">Page {Math.floor(offset / 20) + 1}</span>
    <button className={button} type="button" disabled={next === null} onClick={() => { if (next !== null) setOffset(next); }}>Next</button>
  </nav>;
}
