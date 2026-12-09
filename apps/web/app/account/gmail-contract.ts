export const GMAIL = "/api/v1/gmail/workflows";
export type GmailAction = "unread" | "search" | "message" | "thread" | "follow_ups" | "draft";

function record(value: unknown): value is Record<string, unknown> {
  return typeof value === "object" && value !== null && !Array.isArray(value);
}

function readEvidence(item: unknown) {
  if (!record(item)) return null;
  const { message_id, thread_id, timestamp, subject, excerpt, direction, unread, important, recommendation } = item;
  const id = /^[A-Za-z0-9_-]{1,80}$/;
  if (typeof message_id !== "string" || !id.test(message_id) ||
      !(thread_id === null || (typeof thread_id === "string" && id.test(thread_id))) ||
      !(timestamp === null || (typeof timestamp === "string" && Number.isFinite(Date.parse(timestamp)))) ||
      typeof subject !== "string" || subject.length > 320 ||
      typeof excerpt !== "string" || excerpt.length > 720 ||
      typeof direction !== "string" || !["inbound", "outbound", "unknown"].includes(direction) ||
      typeof unread !== "boolean" || typeof important !== "boolean" ||
      typeof recommendation !== "string" || !["reply_needed", "awaiting_reply", "review", "none"].includes(recommendation)) {
    return null;
  }
  return { message_id, thread_id, timestamp, subject, excerpt, direction, unread, important, recommendation };
}

export function gmailResult(value: unknown) {
  if (!record(value) || !Array.isArray(value.items) || value.items.length > 8 ||
      typeof value.partial !== "boolean" ||
      !(value.draft === null || (typeof value.draft === "string" && value.draft.length < 1000))) return null;
  const items = value.items.map(readEvidence);
  if (items.some((item) => item === null)) return null;
  return { items: items.filter((item) => item !== null), partial: value.partial, draft: value.draft };
}

export function gmailError(value: unknown) {
  if (!record(value) || !record(value.detail) || typeof value.detail.code !== "string") return null;
  return [
    "gmail_disabled", "invalid_command", "insufficient", "forbidden", "reconnect", "busy",
    "not_found", "rate_limited", "timeout", "unavailable", "provider_rejected",
    "invalid_provider_response", "response_too_large",
  ].includes(value.detail.code) ? value.detail.code : null;
}
