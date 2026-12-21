import { authHeaders, fetchApi } from "../../../../auth/backend";

const maxRecording = 480_044;
const maxPlayback = 576_044;

class BodyLimit extends Error {}

async function bounded(body: ReadableStream<Uint8Array> | null, limit: number, signal: AbortSignal) {
  if (!body) return null;
  const reader = body.getReader();
  const parts: Uint8Array<ArrayBuffer>[] = [];
  let size = 0;
  const cancel = () => { void reader.cancel().catch(() => undefined); };
  if (signal.aborted) { cancel(); throw signal.reason; }
  signal.addEventListener("abort", cancel, { once: true });
  try {
    while (true) {
      const { done, value } = await reader.read();
      signal.throwIfAborted();
      if (done) return new Blob(parts);
      size += value.byteLength;
      if (size > limit) { cancel(); throw new BodyLimit(); }
      parts.push(new Uint8Array(value));
    }
  } finally {
    signal.removeEventListener("abort", cancel);
    reader.releaseLock();
  }
}

const codes = new Set([
  "speech_disabled", "invalid_audio", "audio_too_large", "no_speech", "transcript_too_long",
  "speech_quota", "rate_limited", "speech_timeout", "timeout", "speech_unavailable",
  "invalid_speech_response", "unavailable", "invalid_command", "busy",
]);

function failure(status: number, code: string | null = null, retry: string | null = null) {
  const headers = new Headers(authHeaders);
  if (retry && /^[1-9]\d{0,3}$/.test(retry)) headers.set("Retry-After", retry);
  return Response.json({ code }, { status, headers });
}

type VoiceOperation = "status" | "transcribe" | "synthesize";

async function forward(request: Request, operation: VoiceOperation) {
  const headers = new Headers();
  for (const name of ["cookie", "origin", "x-csrf-token"]) {
    const value = request.headers.get(name);
    if (value !== null) headers.set(name, value);
  }
  let body: Blob | undefined;
  if (operation !== "status") {
    const media = operation === "transcribe" ? "audio/wav" : "application/json";
    if (request.headers.get("content-type") !== media) return failure(415);
    headers.set("Content-Type", media);
    try {
      body = (await bounded(request.body, operation === "transcribe" ? maxRecording : 128,
        AbortSignal.any([request.signal, AbortSignal.timeout(3000)]))) ?? undefined;
    } catch (reason) {
      return failure(reason instanceof BodyLimit ? 413 : 408);
    }
  }
  try {
    const deadline = AbortSignal.any([request.signal, AbortSignal.timeout(14_000)]);
    const upstream = await fetchApi(`/api/v1/speech/${operation}`, {
      method: operation === "status" ? "GET" : "POST", headers, body, signal: deadline,
    });
    const media = upstream.headers.get("content-type")?.split(";")[0]?.trim();
    if (!upstream.ok) {
      if (![401, 403, 408, 413, 415, 422, 429, 502, 503, 504].includes(upstream.status)) {
        await upstream.body?.cancel();
        return failure(503);
      }
      const data = media === "application/json" ? await bounded(upstream.body, 1024, deadline) : null;
      if (media !== "application/json") await upstream.body?.cancel();
      const code: unknown = data ? JSON.parse(await data.text())?.detail?.code : null;
      return failure(upstream.status, typeof code === "string" && codes.has(code) ? code : null,
        upstream.headers.get("Retry-After"));
    }
    const responseHeaders = new Headers(authHeaders);
    const timing = upstream.headers.get("Server-Timing");
    if (timing && /^speech;dur=\d{1,8}(?:\.\d{1,3})?$/.test(timing)) responseHeaders.set("Server-Timing", timing);
    if (operation === "synthesize") {
      if (media !== "audio/wav") { await upstream.body?.cancel(); return failure(502); }
      const audio = await bounded(upstream.body, maxPlayback, deadline);
      if (!audio?.size) return failure(502);
      responseHeaders.set("Content-Type", "audio/wav");
      responseHeaders.set("X-Content-Type-Options", "nosniff");
      return new Response(audio, { headers: responseHeaders });
    }
    if (media !== "application/json") { await upstream.body?.cancel(); return failure(502); }
    const data = await bounded(upstream.body, 4096, deadline);
    const value: unknown = data ? JSON.parse(await data.text()) : null;
    if (!value || typeof value !== "object") return failure(502);
    if (operation === "status" && "enabled" in value && typeof value.enabled === "boolean" &&
      "synthetic_only" in value && typeof value.synthetic_only === "boolean") {
      return Response.json({ enabled: value.enabled, synthetic_only: value.synthetic_only }, { headers: responseHeaders });
    }
    if (operation === "transcribe" && "text" in value && typeof value.text === "string" &&
      value.text.trim() && [...value.text].length <= 240) {
      return Response.json({ text: value.text }, { headers: responseHeaders });
    }
    return failure(502);
  } catch (reason) {
    return failure(reason instanceof BodyLimit || reason instanceof SyntaxError ? 502 : 503);
  }
}

export async function GET(request: Request, context: RouteContext<"/api/v1/speech/[operation]">) {
  const { operation } = await context.params;
  return operation === "status" ? forward(request, operation) : failure(404);
}

export async function POST(request: Request, context: RouteContext<"/api/v1/speech/[operation]">) {
  const { operation } = await context.params;
  return operation === "transcribe" || operation === "synthesize" ? forward(request, operation) : failure(404);
}
