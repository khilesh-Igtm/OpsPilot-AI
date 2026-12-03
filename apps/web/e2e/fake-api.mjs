import { createServer } from "node:http";

const origin = "http://127.0.0.1:13132";
const csrf = "synthetic-csrf";
const session = "opspilot_session=synthetic-session";
const flow = "opspilot_oauth=synthetic-flow";
const cookieFlags = "; Path=/; HttpOnly; SameSite=Lax";
const currentId = "00000000-0000-4000-8000-000000000001";
const otherId = "00000000-0000-4000-8000-000000000002";
const foreignId = "00000000-0000-4000-8000-000000000003";
const dates = {
  created_at: "2026-01-01T00:00:00Z",
  last_activity_at: "2026-01-01T01:00:00Z",
  expires_at: "2026-01-08T00:00:00Z",
};
let otherActive = true;

createServer((request, response) => {
  const url = new URL(request.url, origin);
  const cookies = (request.headers.cookie ?? "").split("; ");
  const signedIn = cookies.includes(session);
  const canMutate = request.headers.origin === origin && request.headers["x-csrf-token"] === csrf;
  response.setHeader("Cache-Control", "no-store");
  const redirect = (destination) => response.writeHead(303, { Location: origin + destination }).end();
  const json = (status, value) => {
    response.writeHead(status, { "Content-Type": "application/json" }).end(JSON.stringify(value));
  };
  const identityHeaders = ["x-user-id", "x-forwarded-user", "x-role", "authorization"];
  if (url.pathname.startsWith("/api/auth/") && identityHeaders.some((name) => name in request.headers)) {
    return json(400, { detail: "Unexpected identity header" });
  }

  switch (url.pathname) {
    case "/health":
    case "/ready":
      return json(200, { status: "ok" });
    case "/api/auth/google/login":
      response.setHeader("Set-Cookie", flow + cookieFlags);
      return redirect("/api/auth/google/callback?state=synthetic-state&code=synthetic-code");
    case "/api/auth/google/callback":
      if (!cookies.includes(flow) || url.searchParams.get("state") !== "synthetic-state") {
        return redirect("/?auth=invalid");
      }
      response.setHeader("Set-Cookie", [
        session + cookieFlags, "opspilot_oauth=; Max-Age=0" + cookieFlags,
      ]);
      otherActive = true;
      return redirect("/account");
    case "/api/auth/me":
      return cookies.includes(session)
        ? json(200, { user: { id: "synthetic-id", email: "browser@example.test", display_name: "Browser Test" }, csrf_token: csrf })
        : json(401, { detail: "Sign in required" });
    case "/api/auth/sessions":
      if (!signedIn) return json(401, { detail: "Sign in required" });
      return json(200, [
        { id: currentId, current: true, ...dates },
        ...(otherActive ? [{ id: otherId, current: false, ...dates }] : []),
      ]);
    case `/api/auth/sessions/${otherId}`:
      if (!signedIn) return json(401, { detail: "Sign in required" });
      if (!canMutate) return json(403, { detail: "Forbidden" });
      otherActive = false;
      return response.writeHead(204).end();
    case `/api/auth/sessions/${foreignId}`:
      if (!signedIn) return json(401, { detail: "Sign in required" });
      if (!canMutate) return json(403, { detail: "Forbidden" });
      return json(404, { detail: "Session not found" });
    case "/api/auth/activity":
      if (!signedIn) return json(401, { detail: "Sign in required" });
      if (!canMutate) return json(403, { detail: "Forbidden" });
      return response.writeHead(204).end();
    case "/api/auth/logout":
    case "/api/auth/logout-all":
      if (!canMutate) {
        return json(403, { detail: "Forbidden" });
      }
      response.setHeader("Set-Cookie", "opspilot_session=; Max-Age=0" + cookieFlags);
      return response.writeHead(204).end();
    default:
      return json(404, { detail: "Not found" });
  }
}).listen(13131, "127.0.0.1");
