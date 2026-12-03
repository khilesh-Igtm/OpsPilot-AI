export const ACTIVITY_HEADER = "X-Session-Activity-Interval";

export type AuthPath = "google/login" | "google/callback" | "me" | "logout"
  | "logout-all" | "activity" | "sessions" | `sessions/${string}`;

export type Session = {
  user: { id: string; email: string; display_name: string | null };
  csrf_token: string;
};

export type AuthFailure = "unauthenticated" | "forbidden" | "unavailable" | "network" | "malformed";
export type SessionResult =
  | { kind: "authenticated"; session: Session; activityIntervalSeconds: number }
  | { kind: AuthFailure };

export const authMessages: Record<AuthFailure, string> = {
  unauthenticated: "Your session ended. Sign in again to continue.",
  forbidden: "The request was refused. Refresh your session before trying again.",
  unavailable: "Authentication is temporarily unavailable.",
  network: "Could not reach authentication. Check your connection and try again.",
  malformed: "Authentication returned an unexpected response.",
};

export const signInErrors = {
  denied: "Google sign-in was cancelled.",
  invalid: "This sign-in request is invalid or expired. Try again.",
  unavailable: "Sign-in is temporarily unavailable. Try again.",
};

export function signInError(value: string | string[] | undefined) {
  return value === "denied" || value === "invalid" || value === "unavailable"
    ? signInErrors[value] : null;
}

function parseSession(body: unknown): Session | null {
  if (
    typeof body !== "object" || body === null ||
    !("csrf_token" in body) || typeof body.csrf_token !== "string" || !/^[a-f0-9]{64}$/.test(body.csrf_token) ||
    !("user" in body) || typeof body.user !== "object" || body.user === null ||
    !("id" in body.user) || typeof body.user.id !== "string" ||
    !/^[a-f0-9]{8}(?:-[a-f0-9]{4}){3}-[a-f0-9]{12}$/i.test(body.user.id) ||
    !("email" in body.user) || typeof body.user.email !== "string" || !body.user.email ||
    !("display_name" in body.user) ||
    (typeof body.user.display_name !== "string" && body.user.display_name !== null)
  ) return null;
  const { id, email, display_name } = body.user;
  return { user: { id, email, display_name }, csrf_token: body.csrf_token };
}

export type AuthResponse =
  | { kind: "ok"; response: Response }
  | { kind: "not-found" | AuthFailure };

export async function classifyResponse(response: Response): Promise<AuthResponse> {
  if (response.ok) return { kind: "ok", response };
  if (response.status === 401) return { kind: "unauthenticated" };
  if (response.status === 403) return { kind: "forbidden" };
  if (response.status === 404) return { kind: "not-found" };
  if (response.status === 503) {
    const error: unknown = await response.json().catch(() => null);
    if (typeof error === "object" && error !== null && "code" in error) {
      if (error.code === "network" || error.code === "malformed") return { kind: error.code };
    }
    return { kind: "unavailable" };
  }
  return { kind: "malformed" };
}

export async function readSessionResponse(result: AuthResponse): Promise<SessionResult> {
  if (result.kind === "not-found") return { kind: "malformed" };
  if (result.kind !== "ok") return { kind: result.kind };
  const response = result.response;
  if (response.status !== 200) return { kind: "malformed" };
  const session = parseSession(await response.json().catch(() => null));
  if (!session) return { kind: "malformed" };
  const interval = Number(response.headers.get(ACTIVITY_HEADER));
  return {
    kind: "authenticated", session,
    activityIntervalSeconds: Number.isInteger(interval) && interval >= 1 && interval <= 60 ? interval : 60,
  };
}
