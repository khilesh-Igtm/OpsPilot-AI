import { createServer } from "node:http";

const origin = "http://127.0.0.1:13132";
const csrf = "a".repeat(64);
const session = "opspilot_session=synthetic-session";
const alternateSession = "opspilot_session=synthetic-alternate";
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
  const alternate = cookies.includes(alternateSession);
  const inactive = ["expired", "revoked", "disabled"].some((mode) => cookies.includes(`fixture-auth=${mode}`));
  const signedIn = !inactive && (cookies.includes(session) || alternate);
  const proof = alternate ? "b".repeat(64) : csrf;
  const canMutate = request.headers.origin === origin && request.headers["x-csrf-token"] === proof;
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
      if (cookies.includes("fixture-auth=upstream-detail")) {
        response.setHeader("Set-Cookie", "opspilot_session=; Max-Age=0" + cookieFlags);
        response.writeHead(503, { "Content-Type": "text/html" }).end("<p>Synthetic upstream diagnostic</p>");
        return;
      }
      if (cookies.includes("fixture-auth=unavailable")) return json(503, { detail: "Authentication unavailable" });
      if (cookies.includes("fixture-auth=forbidden")) return json(403, { detail: "Forbidden" });
      if (cookies.includes("fixture-auth=malformed")) return json(200, { user: { email: "untrusted@example.test" } });
      if (cookies.includes("fixture-auth=unexpected")) return json(502, {});
      response.setHeader("X-Session-Activity-Interval", "19");
      return signedIn
        ? json(200, {
          user: {
            id: alternate ? otherId : currentId,
            email: alternate ? "alternate@example.test" : "browser@example.test",
            display_name: alternate ? "Alternate Test" : "Browser Test",
          },
          csrf_token: proof,
        })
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
