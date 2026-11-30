"use client";

import { useEffect, useState } from "react";

type HealthState = "checking" | "healthy" | "unavailable";

const statusText = {
  checking: { label: "Checking", detail: "Waiting for the API to respond." },
  healthy: { label: "Responding", detail: "The API returned a successful liveness response." },
  unavailable: {
    label: "Unavailable",
    detail: "The API did not return a valid liveness response. Try checking again.",
  },
} satisfies Record<HealthState, { label: string; detail: string }>;

const indicatorColor = {
  checking: "bg-slate-400",
  healthy: "bg-teal-600",
  unavailable: "bg-red-600",
} satisfies Record<HealthState, string>;

export function ApiHealth() {
  const [state, setState] = useState<HealthState>("checking");
  const [attempt, setAttempt] = useState(0);

  useEffect(() => {
    const controller = new AbortController();

    async function checkHealth() {
      try {
        const response = await fetch("/api/health", {
          cache: "no-store",
          signal: controller.signal,
        });
        if (!controller.signal.aborted) {
          setState(response.ok ? "healthy" : "unavailable");
        }
      } catch {
        if (!controller.signal.aborted) {
          setState("unavailable");
        }
      }
    }

    void checkHealth();
    return () => controller.abort();
  }, [attempt]);

  const status = statusText[state];

  return (
    <section
      aria-labelledby="api-title"
      className="mt-9 rounded-2xl border border-slate-200 bg-white p-6 shadow-sm sm:p-8"
    >
      <h2 id="api-title" className="text-lg font-semibold">
        API process
      </h2>
      <p className="mt-2 text-sm text-slate-600">
        Database readiness is checked separately.
      </p>
      <div className="mt-6 flex flex-wrap items-center justify-between gap-5 border-t border-slate-100 pt-6">
        <div role="status">
          <p className="flex items-center gap-2 font-medium">
            <span aria-hidden="true" className={`size-2.5 rounded-full ${indicatorColor[state]}`} />
            {status.label}
          </p>
          <p className="mt-1 text-sm text-slate-600">{status.detail}</p>
        </div>
        <button
          type="button"
          disabled={state === "checking"}
          onClick={() => {
            setState("checking");
            setAttempt((previous) => previous + 1);
          }}
          className="rounded-lg border border-teal-900 px-4 py-2 text-sm font-semibold text-teal-900 enabled:hover:bg-teal-50 focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-teal-700 disabled:opacity-50"
        >
          Check again
        </button>
      </div>
    </section>
  );
}
