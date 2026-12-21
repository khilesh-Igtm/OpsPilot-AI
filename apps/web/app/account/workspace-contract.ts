export const WORKSPACE = "/api/connections/google";
const statuses = new Set(["unconfigured", "disconnected", "connected", "reconnect", "revoking"]);
export const notices = new Map([
  ["connected", "Google Workspace permissions updated."],
  ["denied", "Google consent was declined."],
  ["invalid", "This consent request expired or belongs to another session. Start again."],
  ["insufficient", "Google did not grant the required permissions."],
  ["account_mismatch", "Select the Google account you used to sign in."],
  ["reconnect", "Google did not return a usable grant. Try connecting again."],
  ["busy", "A connection change is in progress. Try again shortly."],
  ["unavailable", "Google Workspace is temporarily unavailable. Try again."],
]);

export function connectionStatus(value: unknown) {
  if (
    typeof value !== "object" || value === null ||
    !("status" in value) || typeof value.status !== "string" || !statuses.has(value.status) ||
    !("gmail" in value) || typeof value.gmail !== "boolean" ||
    !("calendar" in value) || typeof value.calendar !== "boolean"
  ) return null;
  return {
    status: value.status, gmail: value.gmail, calendar: value.calendar,
    gmail_readonly: "gmail_readonly" in value && value.gmail_readonly === true,
    gmail_agent_enabled: "gmail_agent_enabled" in value && value.gmail_agent_enabled === true,
    calendar_events: "calendar_events" in value && value.calendar_events === true,
    calendar_agent_enabled: "calendar_agent_enabled" in value && value.calendar_agent_enabled === true,
    approvals_enabled: "approvals_enabled" in value && value.approvals_enabled === true,
    gmail_send: "gmail_send" in value && value.gmail_send === true,
    calendar_write: "calendar_write" in value && value.calendar_write === true,
  };
}

export function authorizationURL(value: unknown) {
  if (typeof value !== "object" || value === null || !("url" in value) || typeof value.url !== "string") {
    return null;
  }
  const url = URL.parse(value.url);
  return url?.origin === "https://accounts.google.com" && url.pathname === "/o/oauth2/v2/auth" &&
    !url.username && !url.password && !url.hash ? url.href : null;
}
