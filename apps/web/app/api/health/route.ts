const headers = { "Cache-Control": "no-store" };
const upstreamTimeoutMs = 3_000;

export async function GET() {
  try {
    const upstreamOrigin = new URL(process.env.OPSPILOT_API_URL ?? "http://127.0.0.1:8000");
    if (!["http:", "https:"].includes(upstreamOrigin.protocol)) {
      return Response.json({ status: "unavailable" }, { status: 503, headers });
    }

    const response = await fetch(new URL("/health", upstreamOrigin), {
      cache: "no-store",
      redirect: "error",
      signal: AbortSignal.timeout(upstreamTimeoutMs),
    });
    if (response.ok) {
      const body: unknown = await response.json();
      if (typeof body === "object" && body !== null && "status" in body && body.status === "ok") {
        return Response.json({ status: "ok" }, { headers });
      }
    }
  } catch {
    // Connection, timeout, and response decoding failures share the public status.
  }

  return Response.json({ status: "unavailable" }, { status: 503, headers });
}
