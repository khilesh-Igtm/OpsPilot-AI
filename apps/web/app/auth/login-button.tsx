"use client";

import { useState } from "react";

export function LoginButton() {
  const [loading, setLoading] = useState(false);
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
