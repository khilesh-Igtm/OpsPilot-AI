import { authHeaders, fetchAuth } from "../../../auth/backend";
import { ACCOUNT } from "../../../auth/routes";
import { ACTIVITY_HEADER, signInError, type AuthPath } from "../../../auth/session";

type Context = { params: Promise<{ path: string[] }> };

function callbackLocation(location: string) {
  const target = URL.parse(location);
  if (!target || !["http:", "https:"].includes(target.protocol)) return null;
  if (target.pathname === ACCOUNT && !target.search && !target.hash) return ACCOUNT + "?signed-in=1";
  const error = target.searchParams.get("auth");
  if (target.pathname === "/" && signInError(error ?? undefined)) return "/sign-in?auth=" + error;
  return null;
}

function unavailable(navigation: boolean, code: "network" | "malformed") {
  if (navigation) {
    return new Response(null, {
      status: 303, headers: { ...authHeaders, Location: "/sign-in?auth=unavailable" },
    });
  }
  return Response.json({ detail: "Authentication unavailable", code }, { status: 503, headers: authHeaders });
}

async function publicAuthError(upstream: Response, headers: Headers) {
  const { status } = upstream;
  if (status === 401) return Response.json({ detail: "Sign in required" }, { status, headers });
  if (status === 404) return Response.json({ detail: "Session not found" }, { status, headers });
  if (status === 503) return Response.json({ detail: "Authentication unavailable" }, { status, headers });

  const body: unknown = await upstream.json().catch(() => null);
  const detail = typeof body === "object" && body !== null && "detail" in body &&
    (body.detail === "Forbidden origin" || body.detail === "Invalid CSRF token")
    ? body.detail : "Forbidden";
  return Response.json({ detail }, { status, headers });
}

async function forward(request: Request, context: Context) {
  const path = (await context.params).path.join("/");
  const navigation = path === "google/login" || path === "google/callback";
  const headers = new Headers(authHeaders);
  const session = /^sessions\/([a-f0-9]{8}-[a-f0-9]{4}-[a-f0-9]{4}-[a-f0-9]{4}-[a-f0-9]{12})$/i.exec(path);
  let endpoint: AuthPath;
  let method = "GET";
  if (navigation || path === "me" || path === "sessions") {
    endpoint = path;
  } else if (path === "logout" || path === "logout-all" || path === "activity") {
    endpoint = path;
    method = "POST";
  } else if (session) {
    endpoint = `sessions/${session[1]}`;
    method = "DELETE";
  } else {
    return Response.json({ detail: "Not found" }, { status: 404, headers });
  }
  if (request.method !== method) {
    return Response.json({ detail: "Method not allowed" }, { status: 405, headers });
  }

  const forwarded = new Headers();
  for (const name of ["cookie", "origin", "x-csrf-token"]) {
    const value = request.headers.get(name);
    if (value !== null) forwarded.set(name, value);
  }

  const query = new URLSearchParams();
  if (path === "google/callback") {
    const source = new URL(request.url).searchParams;
    for (const name of ["state", "code", "error", "iss"]) {
      for (const value of source.getAll(name)) query.append(name, value);
    }
  }

  try {
    const upstream = await fetchAuth(endpoint, { method, headers: forwarded }, query);
    const location = upstream.headers.get("location");
    if (navigation && upstream.status === 303 && location) {
      const target = path === "google/callback" ? callbackLocation(location) : location;
      if (!target) return unavailable(true, "malformed");
      for (const cookie of upstream.headers.getSetCookie()) headers.append("Set-Cookie", cookie);
      headers.set("Location", target);
      return new Response(null, { status: 303, headers });
    }
    if (!navigation && upstream.status === 204) {
      for (const cookie of upstream.headers.getSetCookie()) headers.append("Set-Cookie", cookie);
      return new Response(null, { status: 204, headers });
    }
    if (!navigation && [401, 403, 404, 503].includes(upstream.status)) {
      return await publicAuthError(upstream, headers);
    }
    if (!navigation && upstream.status === 200) {
      const content = await upstream.text();
      const interval = upstream.headers.get(ACTIVITY_HEADER);
      if (path === "me" && interval !== null) headers.set(ACTIVITY_HEADER, interval);
      headers.set("Content-Type", "application/json");
      return new Response(content, { status: upstream.status, headers });
    }
  } catch {
    return unavailable(navigation, "network");
  }
  return unavailable(navigation, "malformed");
}

export const GET = forward;
export const POST = forward;
export const DELETE = forward;
