import Link from "next/link";
import { redirect } from "next/navigation";

import { readServerSession } from "../auth/backend";
import { ACCOUNT, signInPath } from "../auth/routes";
import { authMessages } from "../auth/session";
import { AccountSession } from "./account-session";

export default async function Account({
  searchParams,
}: {
  searchParams: Promise<{ "signed-in"?: string | string[]; workspace?: string | string[] }>;
}) {
  const [current, query] = await Promise.all([readServerSession(), searchParams]);
  if (current.kind === "unauthenticated") redirect(signInPath());

  return (
    <main className="mx-auto max-w-4xl px-6 py-12 sm:px-8 sm:py-20">
      <Link className="text-sm font-semibold text-teal-900 underline" href="/">System status</Link>
      <h1 className="mt-6 text-4xl font-semibold tracking-tight">Your account</h1>
      {current.kind === "authenticated" ? (
        <AccountSession signedIn={query["signed-in"] === "1"}
          workspaceOutcome={typeof query.workspace === "string" ? query.workspace : undefined} />
      ) : (
        <div className="mt-6">
          <p role="alert">{authMessages[current.kind]}</p>
          <a className="mt-3 inline-block font-semibold underline" href={ACCOUNT}>Try again</a>
        </div>
      )}
    </main>
  );
}
