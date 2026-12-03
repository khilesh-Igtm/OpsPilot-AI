"use client";

import { useState } from "react";

export function LogoutButton({ csrfToken }: { csrfToken: string }) {
  const [status, setStatus] = useState<"idle" | "loading" | "error">("idle");

  async function logout() {
    setStatus("loading");
    try {
      const response = await fetch("/api/auth/logout", {
        method: "POST",
        headers: { "X-CSRF-Token": csrfToken },
        cache: "no-store",
        signal: AbortSignal.timeout(16_000),
      });
      if (response.status === 204) {
        window.location.replace("/");
        return;
      }
    } catch {
      // Keep the page available for a retry.
    }
    setStatus("error");
  }

  return (
    <div className="mt-6">
      <button
        className="rounded-lg border border-teal-900 px-4 py-2 text-sm font-semibold text-teal-900 disabled:opacity-50"
        disabled={status === "loading"}
        onClick={() => void logout()}
        type="button"
      >
        {status === "loading" ? "Signing out…" : "Sign out"}
      </button>
      {status === "error" && <p className="mt-3 text-red-700" role="alert">Sign-out failed. Try again.</p>}
    </div>
  );
}
