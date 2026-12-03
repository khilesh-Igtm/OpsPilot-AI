"use client";

import { useEffect, useState } from "react";

import { onSessionChange } from "./client";

export function LoginButton() {
  const [loading, setLoading] = useState(false);

  useEffect(() => onSessionChange(() => window.location.reload()), []);

  return (
    <button
      aria-busy={loading}
      className="inline-flex rounded-lg border border-slate-300 bg-white px-4 py-2 text-sm font-semibold text-slate-900 hover:bg-slate-50"
      disabled={loading}
      onClick={() => {
        setLoading(true);
        window.location.assign("/api/auth/google/login");
      }}
      type="button"
    >
      {loading ? "Opening Google…" : "Continue with Google"}
    </button>
  );
}
