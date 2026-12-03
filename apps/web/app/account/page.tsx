import { headers } from "next/headers";
import Link from "next/link";
import { redirect } from "next/navigation";

import { readSession } from "../auth/backend";
import { LogoutButton } from "./logout-button";
import { SessionPanel } from "./session-panel";

export default async function Account() {
  const requestHeaders = await headers();
  const session = await readSession(requestHeaders.get("cookie") ?? "");
  if (session === "unauthenticated") redirect("/");

  return (
    <main className="mx-auto max-w-4xl px-6 py-12 sm:px-8 sm:py-20">
      <Link className="text-sm font-semibold text-teal-900 underline" href="/">System status</Link>
      <h1 className="mt-6 text-4xl font-semibold tracking-tight">Your account</h1>
      {session === "unavailable" ? (
        <p className="mt-6 text-slate-700" role="alert">
          Account details are temporarily unavailable. Reload to try again.
        </p>
      ) : (
        <>
          <section className="mt-8 rounded-2xl border border-slate-200 bg-white p-6 shadow-sm sm:p-8">
            {session.user.display_name && (
              <p className="text-xl font-semibold">{session.user.display_name}</p>
            )}
            <p className="mt-1 break-words text-slate-700">{session.user.email}</p>
            <LogoutButton csrfToken={session.csrf_token} />
          </section>
          <SessionPanel
            csrfToken={session.csrf_token}
            activityIntervalSeconds={session.activityIntervalSeconds}
          />
        </>
      )}
    </main>
  );
}
