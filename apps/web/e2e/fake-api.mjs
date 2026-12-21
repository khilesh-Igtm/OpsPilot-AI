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
const workspace = new Map();
const consents = new Map();
const approvalRows = new Map();

createServer(async (request, response) => {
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
  if (url.pathname.startsWith("/api/v1/dashboard")) {
    if (!signedIn) return json(401, {});
    const enabled = cookies.includes("fixture-dashboard=enabled") && !alternate;
    const execution = {
      id: currentId, source: "workspace", workflow: "gmail_unread", status: "succeeded",
      mode: "live", created_at: dates.created_at, updated_at: dates.created_at, duration_ms: 250,
    };
    const event = {
      id: otherId, execution_id: currentId, source: "workspace",
      event: "succeeded", created_at: dates.created_at, version: null,
    };
    if (url.pathname === "/api/v1/dashboard") return json(200, {
      retained_executions: enabled ? 1 : 0, pending_approvals: 0,
      completed: enabled ? 1 : 0, recent: enabled ? [execution] : [],
    });
    if (url.pathname === "/api/v1/dashboard/executions") {
      const source = url.searchParams.get("source");
      return json(200, { items: enabled && (!source || source === "workspace") ? [execution] : [], next_offset: null });
    }
    if (url.pathname === "/api/v1/dashboard/audit") return json(200, { items: enabled ? [event] : [], next_offset: null });
    return enabled && url.pathname.endsWith(`/workspace/${currentId}`) ? json(200, {
      execution, failure: null, tools: [{ name: "gmail_search", status: "completed" }], audit: [event],
    }) : json(404, {});
  }
  if (url.pathname.startsWith("/api/v1/speech/")) {
    if (!signedIn) return json(401, { detail: "Sign in required" });
    if (url.pathname.endsWith("/status")) return json(200, {
      enabled: !cookies.includes("fixture-speech=disabled"), synthetic_only: cookies.includes("fixture-speech=free"),
    });
    if (!canMutate) return json(403, { detail: "Forbidden" });
    const chunks = [];
    for await (const chunk of request) chunks.push(chunk);
    const body = Buffer.concat(chunks);
    if (url.pathname.endsWith("/transcribe")) {
      if (request.headers["content-type"] !== "audio/wav" || body.length <= 44 ||
          body.toString("ascii", 0, 4) !== "RIFF" || body.readUInt32LE(24) !== 16000) {
        return json(422, { detail: { code: "invalid_audio" } });
      }
      if (cookies.includes("fixture-speech=silence")) return json(422, { detail: { code: "no_speech" } });
      if (cookies.includes("fixture-speech=provider")) return json(503, { detail: { code: "speech_unavailable" } });
      response.setHeader("Server-Timing", "speech;dur=22.0");
      return json(200, { text: "Summarize unread", secret: "synthetic-upstream-only" });
    }
    if (url.pathname.endsWith("/synthesize") && body.toString() === '{"cue":"gmail_results"}') {
      const audio = Buffer.alloc(44 + 16000 * 2 * 5);
      audio.write("RIFF");
      audio.writeUInt32LE(audio.length - 8, 4);
      audio.write("WAVEfmt ", 8);
      audio.writeUInt32LE(16, 16);
      audio.writeUInt16LE(1, 20);
      audio.writeUInt16LE(1, 22);
      audio.writeUInt32LE(16000, 24);
      audio.writeUInt32LE(32000, 28);
      audio.writeUInt16LE(2, 32);
      audio.writeUInt16LE(16, 34);
      audio.write("data", 36);
      audio.writeUInt32LE(audio.length - 44, 40);
      return response.writeHead(200, { "Content-Type": "audio/wav" }).end(audio);
    }
    return json(422, { detail: { code: "invalid_command" } });
  }
  const identityHeaders = ["x-user-id", "x-forwarded-user", "x-role", "authorization"];
  if (url.pathname.startsWith("/api/auth/") && identityHeaders.some((name) => name in request.headers)) {
    return json(400, { detail: "Unexpected identity header" });
  }

  if (url.pathname.startsWith("/api/v1/approvals")) {
    if (!signedIn) return json(401, { detail: "Sign in required" });
    if (!cookies.includes("fixture-approvals=enabled")) return json(503, { detail: { code: "approvals_disabled" } });
    if (request.method === "GET") return json(200, approvalRows.get(proof) ?? []);
    if (!canMutate) return json(403, { detail: "Forbidden" });
    const chunks = [];
    for await (const chunk of request) chunks.push(chunk);
    const command = JSON.parse(Buffer.concat(chunks).toString());
    if (url.pathname === "/api/v1/approvals") {
      const pending = command.actions.map((action, index) => ({
        id: `00000000-0000-4000-8000-00000000001${index}`, run_id: "00000000-0000-4000-8000-000000000020",
        kind: action.kind, mode: "demo", status: "pending", version: 1, digest: "a".repeat(64),
        expires_at: "2090-01-01T00:00:00Z", updated_at: "2089-12-31T23:30:00Z", reason: null,
        payload: { action, event: null, thread: null }, internal_secret: "synthetic-upstream-only",
      }));
      approvalRows.set(proof, pending);
      return json(200, pending);
    }
    const id = url.pathname.split("/").at(-2);
    const row = approvalRows.get(proof)?.find((item) => item.id === id);
    if (!row) return json(404, { detail: { code: "not_found" } });
    if (command.version !== row.version || command.digest !== row.digest) {
      return json(409, { detail: { code: "approval_changed" } });
    }
    if (command.decision === "edit" && row.status === "pending") {
      row.version += 1;
      row.digest = "b".repeat(64);
      row.payload.action = command.action;
    }
    if (command.decision === "approve" && command.confirm && row.status === "pending") {
      row.status = "succeeded";
      row.payload = null;
    }
    return json(200, row);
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
    case "/api/connections/google": {
      if (!signedIn) return json(401, { detail: "Sign in required" });
      if (request.method === "DELETE") {
        if (!canMutate) return json(403, { detail: "Forbidden" });
        workspace.delete(proof);
        consents.delete(proof);
        return response.writeHead(204).end();
      }
      const capabilities = workspace.get(proof);
      return json(200, {
        status: capabilities?.size ? "connected" : "disconnected",
        gmail: capabilities?.has("gmail") || capabilities?.has("gmail_readonly") || false,
        calendar: capabilities?.has("calendar") ?? false,
        gmail_readonly: capabilities?.has("gmail_readonly") ?? false,
        gmail_agent_enabled: cookies.includes("fixture-gmail=enabled"),
        calendar_agent_enabled: cookies.includes("fixture-calendar=enabled"),
        calendar_events: capabilities?.has("calendar_events") ?? false,
        approvals_enabled: cookies.includes("fixture-approvals=enabled"),
        gmail_send: capabilities?.has("gmail_send") ?? false,
        calendar_write: capabilities?.has("calendar_write") ?? false,
      });
    }
    case "/api/connections/google/authorize/gmail":
    case "/api/connections/google/authorize/gmail_readonly":
    case "/api/connections/google/authorize/gmail_send":
    case "/api/connections/google/authorize/calendar_write":
    case "/api/connections/google/authorize/calendar_events":
    case "/api/connections/google/authorize/calendar": {
      if (!signedIn) return json(401, { detail: "Sign in required" });
      if (!canMutate) return json(403, { detail: "Forbidden" });
      if (cookies.includes("fixture-workspace=external")) return json(200, { url: "https://outside.test/" });
      const capability = url.pathname.split("/").at(-1);
      consents.set(proof, capability);
      return json(200, { url: "https://accounts.google.com/o/oauth2/v2/auth?state=workspace-test" });
    }
    case "/api/connections/google/callback": {
      const permission = consents.get(proof);
      if (!signedIn || !permission || url.searchParams.get("state") !== "workspace-test") {
        return redirect("/account?workspace=invalid");
      }
      consents.delete(proof);
      if (url.searchParams.has("error")) return redirect("/account?workspace=denied");
      const capabilities = workspace.get(proof) ?? new Set();
      capabilities.add(permission);
      workspace.set(proof, capabilities);
      return redirect("/account?workspace=connected");
    }
    case "/api/v1/gmail/workflows":
      if (!signedIn) return json(401, { detail: "Sign in required" });
      if (!canMutate) return json(403, { detail: "Forbidden" });
      if (!workspace.get(proof)?.has("gmail_readonly")) return json(403, { detail: { code: "insufficient" } });
      if (cookies.includes("fixture-gmail-error=reconnect")) return json(409, { detail: { code: "reconnect" } });
      response.setHeader("Server-Timing", "workspace;dur=12.5");
      return json(200, {
        items: [{
          message_id: "example-one", thread_id: "thread-one", timestamp: "2026-01-01T00:00:00Z",
          subject: "Synthetic proposal", excerpt: "<img src=x onerror=alert(1)> Review the estimate",
          direction: cookies.includes("fixture-calendar=enabled") ? "inbound" : "outbound",
          unread: false, important: true, recommendation: "awaiting_reply",
        }],
        partial: true, draft: null, secret: "synthetic-upstream-only",
      });
    case "/api/v1/calendar/workflows":
      if (!signedIn) return json(401, { detail: "Sign in required" });
      if (!canMutate) return json(403, { detail: "Forbidden" });
      if (!workspace.get(proof)?.has("calendar_events")) return json(403, { detail: { code: "insufficient" } });
      response.setHeader("Server-Timing", "workspace;dur=18.2");
      return json(200, {
        events: [{ id: "one-event", start: "2090-03-08T10:00:00Z", end: "2090-03-08T11:00:00Z",
          title: "<img src=x> Synthetic agenda", all_day: false, blocks: true, recurring: false,
          date_start: null, date_end: null }],
        busy: [], slots: [{ start: "2090-03-08T11:00:00Z", end: "2090-03-08T11:30:00Z" }],
        partial: false, conflict: null, notice: null, proposal: "Would 11:00 UTC work?",
        source_message_id: "example-one", secret: "synthetic-upstream-only",
      });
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
