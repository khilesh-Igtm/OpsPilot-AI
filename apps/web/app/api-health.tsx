"use client";

import { useEffect, useState } from "react";

type HealthState = "checking" | "healthy" | "unavailable" | "timeout";
type ProbePath = "/api/health" | "/api/ready";

const statusText = {
  checking: "Checking",
  healthy: "Available",
  unavailable: "Unavailable",
  timeout: "Timed out",
} satisfies Record<HealthState, string>;

const indicatorColor = {
  checking: "bg-slate-400",
  healthy: "bg-teal-600",
  unavailable: "bg-red-600",
  timeout: "bg-amber-600",
} satisfies Record<HealthState, string>;

const probes = [
  { path: "/api/health", label: "API process", detail: "Backend liveness" },
  { path: "/api/ready", label: "Database", detail: "PostgreSQL connectivity" },
] as const;

const initialStatus: Record<ProbePath, HealthState> = {
  "/api/health": "checking",
  "/api/ready": "checking",
};

async function checkStatus(path: ProbePath, signal: AbortSignal): Promise<HealthState> {
  try {
    const response = await fetch(path, { cache: "no-store", signal });
    const body: unknown = await response.json();
    if (typeof body === "object" && body !== null && "status" in body) {
      if (response.status === 200 && body.status === "ok") return "healthy";
      if (response.status === 503 && body.status === "timeout") return "timeout";
    }
  } catch {
    if (signal.aborted) return "timeout";
  }
  return "unavailable";
}

function StatusRow({ label, detail, status }: { label: string; detail: string; status: HealthState }) {
  return (
    <div className="flex flex-wrap items-center justify-between gap-2 border-t border-slate-100 py-4">
      <dt>
        <p className="font-medium">{label}</p>
        <p className="mt-1 text-sm text-slate-600">{detail}</p>
      </dt>
      <dd className="flex items-center gap-2 text-sm font-medium" aria-live="polite">
        <span aria-hidden="true" className={`size-2.5 rounded-full ${indicatorColor[status]}`} />
        {statusText[status]}
      </dd>
    </div>
  );
}

export function ApiHealth() {
  const [states, setStates] = useState(initialStatus);
  const [attempt, setAttempt] = useState(0);

  useEffect(() => {
    const controller = new AbortController();
    let active = true;
    const timer = window.setTimeout(() => controller.abort(), 5_000);
    const checks = probes.map(async ({ path }) => {
      const status = await checkStatus(path, controller.signal);
      if (active) setStates((previous) => ({ ...previous, [path]: status }));
    });
    void Promise.all(checks).finally(() => window.clearTimeout(timer));

    return () => {
      active = false;
      window.clearTimeout(timer);
      controller.abort();
    };
  }, [attempt]);

  return (
    <section
      aria-labelledby="checks-title"
      className="mt-9 rounded-2xl border border-slate-200 bg-white p-6 shadow-sm sm:p-8"
    >
      <div className="mb-4 flex flex-wrap items-center justify-between gap-4">
        <h2 id="checks-title" className="text-lg font-semibold">Service checks</h2>
        <button
          type="button"
          disabled={Object.values(states).includes("checking")}
          onClick={() => {
            setStates(initialStatus);
            setAttempt((previous) => previous + 1);
          }}
          className="rounded-lg border border-teal-900 px-4 py-2 text-sm font-semibold text-teal-900 enabled:hover:bg-teal-50 focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-teal-700 disabled:opacity-50"
        >
          Check again
        </button>
      </div>
      <dl>
        <StatusRow label="Frontend" detail="This status page loaded" status="healthy" />
        {probes.map(({ path, label, detail }) => (
          <StatusRow key={path} label={label} detail={detail} status={states[path]} />
        ))}
      </dl>
    </section>
  );
}
