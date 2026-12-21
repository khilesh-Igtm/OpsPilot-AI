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
    <main id="dashboard" className="mx-auto max-w-[1440px] px-4 py-6 sm:px-8 sm:py-9">
      {current.kind === "authenticated" ? (
        <AccountSession signedIn={query["signed-in"] === "1"}
          workspaceOutcome={typeof query.workspace === "string" ? query.workspace : undefined} />
      ) : (
        <div className="mt-6">
          <h1 className="text-2xl font-semibold">Your account</h1>
          <p role="alert">{authMessages[current.kind]}</p>
          <a className="mt-3 inline-block font-semibold underline" href={ACCOUNT}>Try again</a>
        </div>
      )}
    </main>
  );
}
