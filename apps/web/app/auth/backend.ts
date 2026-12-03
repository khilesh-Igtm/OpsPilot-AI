export const authHeaders = {
  "Cache-Control": "no-store",
  "Referrer-Policy": "no-referrer",
};

export function fetchAuth(
  path: "google/login" | "google/callback" | "me" | "logout",
  init: RequestInit,
  query?: URLSearchParams,
) {
  const origin = new URL(process.env.OPSPILOT_API_URL ?? "http://127.0.0.1:8000");
  if (!["http:", "https:"].includes(origin.protocol)) throw new Error("Invalid API origin");
  const url = new URL(`/api/auth/${path}`, origin);
  if (query) url.search = query.toString();
  return fetch(url, {
    ...init,
    cache: "no-store",
    redirect: "manual",
    signal: AbortSignal.timeout(15_000),
  });
}

type Session = {
  user: { id: string; email: string; display_name: string | null };
  csrf_token: string;
};

export async function readSession(cookie: string): Promise<Session | "unauthenticated" | "unavailable"> {
  try {
    const response = await fetchAuth("me", { headers: { cookie } });
    if (response.status === 401) return "unauthenticated";
    if (response.status === 200) {
      const body: unknown = await response.json();
      if (
        typeof body === "object" && body !== null &&
        "csrf_token" in body && typeof body.csrf_token === "string" &&
        "user" in body && typeof body.user === "object" && body.user !== null &&
        "id" in body.user && typeof body.user.id === "string" &&
        "email" in body.user && typeof body.user.email === "string" &&
        "display_name" in body.user &&
        (typeof body.user.display_name === "string" || body.user.display_name === null)
      ) {
        return {
          user: { id: body.user.id, email: body.user.email, display_name: body.user.display_name },
          csrf_token: body.csrf_token,
        };
      }
    }
  } catch {
    // The protected page handles service unavailability without rendering an account.
  }
  return "unavailable";
}
