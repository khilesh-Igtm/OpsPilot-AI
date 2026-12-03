import Link from "next/link";
import { redirect } from "next/navigation";

import { LoginButton } from "../auth/login-button";
import { readServerSession } from "../auth/backend";
import { returnPath } from "../auth/routes";
import { authMessages, signInError } from "../auth/session";

export default async function SignIn({
  searchParams,
}: {
  searchParams: Promise<{ next?: string | string[]; auth?: string | string[]; reason?: string | string[] }>;
}) {
  const { next, auth, reason } = await searchParams;
  const destination = returnPath(next);
  const current = await readServerSession();
  if (current.kind === "authenticated") redirect(destination);
  const error = signInError(auth);

  return (
    <main className="mx-auto max-w-4xl px-6 py-12 sm:px-8 sm:py-20">
      <Link className="text-sm font-semibold text-teal-900 underline" href="/">System status</Link>
      <h1 className="mt-6 text-4xl font-semibold tracking-tight">Sign in</h1>
      {reason === "session-ended" && <p className="mt-4" role="status">{authMessages.unauthenticated}</p>}
      {reason === "signed-out" && <p className="mt-4" role="status">You’ve signed out.</p>}
      {current.kind === "unauthenticated" ? (
        <div className="mt-6">
          {error && <p className="mb-4 text-red-700" role="alert">{error}</p>}
          <LoginButton />
        </div>
      ) : (
        <div className="mt-6">
          <p role="alert">{authMessages[current.kind]}</p>
          <a className="mt-3 inline-block font-semibold underline" href={"/sign-in?" + new URLSearchParams({ next: destination })}>Try again</a>
        </div>
      )}
    </main>
  );
}
