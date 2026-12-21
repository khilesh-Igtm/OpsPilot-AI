import { authHeaders, fetchApi } from "../../../../auth/backend";

type Context = { params: Promise<{ path?: string[] }> };
const uuid = /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i;
const failure = (status: number) => Response.json({ status }, { status, headers: authHeaders });

export async function GET(request: Request, context: Context) {
  const path = (await context.params).path ?? [];
  const list = path.length === 1 && ["executions", "audit"].includes(path[0]);
  const detail = path.length === 3 && path[0] === "executions" &&
    ["workspace", "agent", "approval"].includes(path[1]) && uuid.test(path[2]);
  if (path.length && !list && !detail) return failure(404);
  const query = new URL(request.url).searchParams;
  const allowed = path[0] === "executions" && list ? ["source", "status", "workflow", "offset", "limit"] : ["offset", "limit"];
  for (const [key, value] of query) {
    if (!list || !allowed.includes(key) || value.length > 32 || query.getAll(key).length !== 1) {
      return failure(422);
    }
  }
  try {
    const target = path.length ? `/api/v1/dashboard/${path.join("/")}` as const : "/api/v1/dashboard";
    const upstream = await fetchApi(target, {
      headers: { cookie: request.headers.get("cookie") ?? "" }, signal: request.signal,
    }, query);
    if (!upstream.ok) return failure([401, 403, 404, 422, 503].includes(upstream.status) ? upstream.status : 503);
    return Response.json(await upstream.json(), { headers: authHeaders });
  } catch {
    return failure(503);
  }
}
