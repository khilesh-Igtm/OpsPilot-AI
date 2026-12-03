export const ACCOUNT = "/account";
const RETURN_PATHS: ReadonlySet<string> = new Set([ACCOUNT]);

export function returnPath(value: string | string[] | undefined) {
  // Add an exact destination here only when it has a server-side guard.
  return typeof value === "string" && RETURN_PATHS.has(value) ? value : ACCOUNT;
}

export type SessionEnd = "session-ended" | "signed-out";

export function signInPath(next = ACCOUNT, reason?: SessionEnd) {
  const query = new URLSearchParams({ next: returnPath(next) });
  if (reason) query.set("reason", reason);
  return "/sign-in?" + query.toString();
}
