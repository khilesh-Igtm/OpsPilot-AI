import { CALENDAR, calendarError, calendarResult } from "../../../../account/calendar-contract";
import { proxyWorkspaceWorkflow } from "../../../../auth/workspace-workflow";

export function POST(request: Request) {
  return proxyWorkspaceWorkflow(request, CALENDAR, calendarResult, calendarError);
}
