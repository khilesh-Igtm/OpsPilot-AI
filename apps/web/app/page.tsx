import { ApiHealth } from "./api-health";
import { AuthNavigation } from "./auth/navigation";
import { signInError } from "./auth/session";

export default async function StatusPage({
  searchParams,
}: {
  searchParams: Promise<{ auth?: string | string[] }>;
}) {
  const { auth } = await searchParams;
  const error = signInError(auth);
  return (
    <>
      <header className="border-b border-slate-200 bg-white">
        <div className="mx-auto flex max-w-4xl items-center gap-3 px-6 py-5 sm:px-8">
          <span
            aria-hidden="true"
            className="grid size-9 place-items-center rounded-lg bg-teal-900 font-bold text-white"
          >
            O
          </span>
          <span className="text-lg font-semibold tracking-tight">OpsPilot AI</span>
        </div>
      </header>
      <main className="mx-auto max-w-4xl px-6 py-12 sm:px-8 sm:py-20">
        <h1 className="text-4xl font-semibold tracking-tight sm:text-5xl">System status</h1>
        <p className="mt-4 text-base text-slate-600">
          Check the web app, API process, and database connectivity.
        </p>
        <AuthNavigation />
        {error && <p className="mt-4 text-sm text-red-700" role="alert">{error}</p>}
        <ApiHealth />
      </main>
    </>
  );
}
