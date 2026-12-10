import { GMAIL, gmailError, gmailResult } from "../../../../account/gmail-contract";
import { proxyWorkspaceWorkflow } from "../../../../auth/workspace-workflow";

export function POST(request: Request) {
  return proxyWorkspaceWorkflow(request, GMAIL, gmailResult, gmailError);
}
