import { authHeaders, fetchApi } from "../../../../auth/backend";
import { authorizationURL, connectionStatus, notices, WORKSPACE } from "../../../../account/workspace-contract";

type Context = { params: Promise<{ path?: string[] }> };

function redirect(outcome: string) {
  return new Response(null, {
    status: 303, headers: { ...authHeaders, Location: `/account?workspace=${outcome}` },
  });
}

function error(status: number) {
  return Response.json({ status }, { status, headers: authHeaders });
}

async function forward(request: Request, context: Context) {
  const path = (await context.params).path?.join("/") ?? "";
  const callback = path === "callback";
  const authorize = ["authorize/gmail", "authorize/calendar", "authorize/gmail_readonly", "authorize/calendar_events",
    "authorize/gmail_send", "authorize/calendar_write"].includes(path);
  if (path && !callback && !authorize) return error(404);
  if (
    (callback && request.method !== "GET") || (authorize && request.method !== "POST") ||
    (!path && request.method !== "GET" && request.method !== "DELETE")
  ) return error(405);

  const forwarded = new Headers();
  for (const name of ["cookie", "origin", "x-csrf-token"]) {
    const value = request.headers.get(name);
    if (value !== null) forwarded.set(name, value);
  }
  const query = new URLSearchParams();
  if (callback) {
    const source = new URL(request.url).searchParams;
    for (const key of ["state", "code", "error", "iss"]) {
      for (const value of source.getAll(key)) query.append(key, value);
    }
  }

  try {
    const upstream = await fetchApi(path ? `${WORKSPACE}/${path}` : WORKSPACE, {
      method: request.method, headers: forwarded,
    }, query);
    if (callback) {
      const target = URL.parse(upstream.headers.get("Location") ?? "");
      const outcome = target?.searchParams.get("workspace");
      return redirect(
        upstream.status === 303 && target?.pathname === "/account" && outcome && notices.has(outcome)
          ? outcome : "unavailable",
      );
    }
    if (request.method === "DELETE" && upstream.status === 204) {
      return new Response(null, { status: 204, headers: authHeaders });
    }
    if ([401, 403, 409, 503].includes(upstream.status)) return error(upstream.status);
    if (upstream.status !== 200) return error(503);
    const payload: unknown = await upstream.json();
    const value = authorize ? authorizationURL(payload) : connectionStatus(payload);
    if (!value) return error(503);
    return Response.json(authorize ? { url: value } : value, { headers: authHeaders });
  } catch {
    return callback ? redirect("unavailable") : error(503);
  }
}

export const GET = forward;
export const POST = forward;
export const DELETE = forward;
