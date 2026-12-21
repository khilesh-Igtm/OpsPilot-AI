import { authHeaders, fetchApi } from "./backend";

function error(status: number, code: string | null = null, retryAfter: string | null = null) {
  const headers = new Headers(authHeaders);
  if (retryAfter && /^[1-9][0-9]{0,3}$/.test(retryAfter)) headers.set("Retry-After", retryAfter);
  return Response.json({ status, code }, { status, headers });
}

export async function proxyWorkspaceWorkflow(
  request: Request,
  path: `/api/${string}`,
  validateResult: (value: unknown) => unknown,
  validateError: (value: unknown) => string | null,
  limit = 1024,
) {
  try {
    const input = request.body?.getReader();
    if (!input) return error(422);
    const chunks: Uint8Array<ArrayBuffer>[] = [];
    let size = 0;
    const deadline = AbortSignal.timeout(2_000);
    const cancel = () => { void input.cancel().catch(() => undefined); };
    deadline.addEventListener("abort", cancel, { once: true });
    try {
      while (true) {
        const { done, value } = await input.read();
        if (deadline.aborted) return error(408);
        if (done) break;
        size += value.byteLength;
        if (size > limit) {
          cancel();
          return error(413);
        }
        chunks.push(new Uint8Array(value));
      }
    } finally {
      deadline.removeEventListener("abort", cancel);
    }
    const headers = new Headers();
    for (const name of ["cookie", "origin", "x-csrf-token", "content-type"]) {
      const value = request.headers.get(name);
      if (value !== null) headers.set(name, value);
    }
    const upstream = await fetchApi(path, { method: "POST", headers, body: new Blob(chunks) });
    if (upstream.status !== 200) {
      if (![401, 403, 404, 408, 409, 413, 415, 422, 429, 502, 503, 504].includes(upstream.status)) {
        return error(503);
      }
      return error(upstream.status, validateError(await upstream.json()), upstream.headers.get("Retry-After"));
    }
    const result = validateResult(await upstream.json());
    if (!result) return error(502);
    const outgoing = new Headers(authHeaders);
    const timing = upstream.headers.get("Server-Timing");
    if (timing && /^workspace;dur=\d{1,8}(?:\.\d{1,3})?$/.test(timing)) outgoing.set("Server-Timing", timing);
    return Response.json(result, { headers: outgoing });
  } catch {
    return error(503);
  }
}
