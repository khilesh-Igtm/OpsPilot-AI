import { APPROVALS, approval, approvalError, approvals, uuid } from "../../../../account/approval-contract";
import { authHeaders, fetchApi } from "../../../../auth/backend";
import { proxyWorkspaceWorkflow } from "../../../../auth/workspace-workflow";

type Context = { params: Promise<{ path?: string[] }> };
const failure = (status: number, code: string | null = null) => Response.json(
  { status, code }, { status, headers: authHeaders },
);

export async function GET(request: Request, context: Context) {
  if ((await context.params).path?.length) return failure(404);
  try {
    const upstream = await fetchApi(APPROVALS, { headers: { cookie: request.headers.get("cookie") ?? "" } });
    const data: unknown = await upstream.json();
    if (!upstream.ok) return failure([401, 403, 503].includes(upstream.status) ? upstream.status : 503, approvalError(data));
    const result = approvals(data);
    return result ? Response.json(result, { headers: authHeaders }) : failure(502);
  } catch {
    return failure(503);
  }
}

export async function POST(request: Request, context: Context) {
  const parts = (await context.params).path ?? [];
  if (!parts.length) return proxyWorkspaceWorkflow(request, APPROVALS, approvals, approvalError, 32768);
  if (parts.length !== 2 || !uuid.test(parts[0]) || parts[1] !== "decision") return failure(404);
  return proxyWorkspaceWorkflow(request, `${APPROVALS}/${parts[0]}/decision`, approval, approvalError, 32768);
}
