export const APPROVALS = "/api/v1/approvals";
export const uuid = /^[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}$/;
export const kinds = ["gmail_send", "gmail_reply", "calendar_create", "calendar_update", "calendar_cancel"] as const;
export type Kind = typeof kinds[number];
export type Action = {
  kind: "gmail_send" | "gmail_reply"; to: string[]; subject: string; body: string; target?: string | null;
} | {
  kind: "calendar_create" | "calendar_update"; title: string; description: string;
  start: string; end: string; zone: string; attendees: string[];
  notifications: "all" | "none"; target?: string | null;
} | {
  kind: "calendar_cancel"; target: string; notifications: "all" | "none";
};

function object(value: unknown): value is Record<string, unknown> {
  return value !== null && typeof value === "object" && !Array.isArray(value);
}

function strings(value: unknown): value is string[] {
  return Array.isArray(value) && value.length <= 5 && value.every((item) => typeof item === "string");
}

function action(value: unknown): Action | null {
  if (!object(value) || !(value.target == null || typeof value.target === "string")) return null;
  const { kind, target } = value;
  if (kind === "gmail_send" || kind === "gmail_reply") {
    const { to, subject, body } = value;
    return strings(to) && typeof subject === "string" && typeof body === "string"
      ? { kind, to, subject, body, target } : null;
  }
  const { notifications } = value;
  if (notifications !== "all" && notifications !== "none") return null;
  if (kind === "calendar_cancel") return typeof target === "string" ? { kind, target, notifications } : null;
  const { title, description, start, end, zone, attendees } = value;
  return (kind === "calendar_create" || kind === "calendar_update") && typeof title === "string" &&
    typeof description === "string" && typeof start === "string" && typeof end === "string" &&
    typeof zone === "string" && strings(attendees)
    ? { kind, title, description, start, end, zone, attendees, target, notifications } : null;
}

function before(value: unknown) {
  if (!object(value)) return null;
  const { title, description, start, end, zone, attendees } = value;
  return typeof title === "string" && typeof description === "string" && typeof start === "string" &&
    typeof end === "string" && typeof zone === "string" && strings(attendees)
    ? { title, description, start, end, zone, attendees } : null;
}

export function approval(value: unknown) {
  if (!object(value)) return null;
  const { id, run_id, kind, mode, status, version, digest, expires_at, updated_at, reason, payload } = value;
  if (typeof id !== "string" || !uuid.test(id) || typeof run_id !== "string" || !uuid.test(run_id) ||
      typeof kind !== "string" || !kinds.some((entry) => entry === kind) ||
      (mode !== "demo" && mode !== "live") || typeof status !== "string" ||
      !["pending", "checking", "dispatching", "succeeded", "failed", "uncertain", "expired", "rejected"].includes(status) ||
      typeof version !== "number" || !Number.isInteger(version) ||
      typeof digest !== "string" || !/^[0-9a-f]{64}$/.test(digest) ||
      typeof expires_at !== "string" || typeof updated_at !== "string" ||
      !(reason === null || typeof reason === "string")) return null;
  const base = { id, run_id, kind, mode, status, version, digest, expires_at, updated_at, reason };
  if (payload === null) return { ...base, payload: null };
  if (!object(payload)) return null;
  const selected = action(payload.action);
  const original = before(payload.event);
  const thread = object(payload.reply) && typeof payload.reply.thread === "string" ? payload.reply.thread :
    typeof payload.thread === "string" ? payload.thread : null;
  if (!selected || selected.kind !== kind || (payload.event !== null && !original) ||
      (payload.reply != null && !thread)) return null;
  return { ...base, payload: { action: selected, event: original, thread } };
}

export function approvals(value: unknown) {
  if (!Array.isArray(value) || value.length > 25) return null;
  const rows = value.map(approval);
  return rows.some((entry) => entry === null) ? null : rows.filter((entry) => entry !== null);
}

export function approvalError(value: unknown) {
  if (!object(value) || !object(value.detail) || typeof value.detail.code !== "string") return null;
  return ["approvals_disabled", "invalid_command", "invalid_edit", "approval_changed", "grant_changed",
    "insufficient", "reconnect", "test_recipient_required", "reply_changed", "unsupported_event",
    "unsupported_target", "notifications_required", "rate_limited", "too_many_approvals",
    "transport_disabled", "unavailable"].includes(value.detail.code) ? value.detail.code : null;
}
