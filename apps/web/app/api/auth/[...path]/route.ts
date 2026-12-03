import { authHeaders, fetchAuth, type AuthPath } from "../../../auth/backend";

type Context = { params: Promise<{ path: string[] }> };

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
    for (const cookie of upstream.headers.getSetCookie()) headers.append("Set-Cookie", cookie);
    const location = upstream.headers.get("location");
    if (navigation && upstream.status === 303 && location) {
      headers.set("Location", location);
      return new Response(null, { status: 303, headers });
    }
    if (!navigation && upstream.status === 204) {
      return new Response(null, { status: 204, headers });
    }
    if (!navigation && [200, 401, 403, 404, 503].includes(upstream.status)) {
      const content = await upstream.text();
      headers.set("Content-Type", "application/json");
      return new Response(content, { status: upstream.status, headers });
    }
  } catch {
    // Collapse upstream failures to a fixed public response.
  }

  if (navigation) {
    return new Response(null, {
      status: 303, headers: { ...authHeaders, Location: "/?auth=unavailable" },
    });
  }
  return Response.json({ detail: "Authentication unavailable" }, { status: 503, headers: authHeaders });
}

export const GET = forward;
export const POST = forward;
export const DELETE = forward;
