const headers = { "Cache-Control": "no-store" };
const upstreamTimeoutMs = 3_000;

export async function proxyStatus(path: "/health" | "/ready") {
  const signal = AbortSignal.timeout(upstreamTimeoutMs);
  let timedOut = false;

  try {
    const upstreamOrigin = new URL(process.env.OPSPILOT_API_URL ?? "http://127.0.0.1:8000");
    if (["http:", "https:"].includes(upstreamOrigin.protocol)) {
      const response = await fetch(new URL(path, upstreamOrigin), {
        cache: "no-store",
        redirect: "error",
        signal,
      });
      if (response.status === 200 || (path === "/ready" && response.status === 503)) {
        const body: unknown = await response.json();
        if (typeof body === "object" && body !== null && "status" in body) {
          if (response.status === 200 && body.status === "ok") {
            return Response.json({ status: "ok" }, { headers });
          }
          timedOut = response.status === 503 && body.status === "timeout";
        }
      }
    }
  } catch {
    timedOut = signal.aborted;
  }

  const status = path === "/ready" && timedOut ? "timeout" : "unavailable";
  return Response.json({ status }, { status: 503, headers });
}
