export const CALENDAR = "/api/v1/calendar/workflows";

export type CalendarAction = "day" | "week" | "upcoming" | "event" | "availability" | "conflicts" | "slots" | "proposal" | "email_proposal";

function record(value: unknown): value is Record<string, unknown> {
  return typeof value === "object" && value !== null && !Array.isArray(value);
}

function interval(value: unknown) {
  if (!record(value) || typeof value.start !== "string" || typeof value.end !== "string") return null;
  if (!(Date.parse(value.start) < Date.parse(value.end))) return null;
  return { start: value.start, end: value.end };
}

function event(value: unknown) {
  const range = interval(value);
  if (!range || !record(value)) return null;
  const { id, title, all_day, blocks, recurring, date_start, date_end } = value;
  const day = (v: unknown) => v === null || (typeof v === "string" && /^\d{4}-\d\d-\d\d$/.test(v));
  if (typeof id !== "string" || !/^[A-Za-z0-9_-]{1,256}$/.test(id) ||
      typeof title !== "string" || title.length > 320 || typeof all_day !== "boolean" ||
      typeof blocks !== "boolean" || typeof recurring !== "boolean" ||
      !day(date_start) || !day(date_end)) return null;
  return { ...range, id, title, all_day, blocks, recurring, date_start: typeof date_start === "string" ? date_start : null,
    date_end: typeof date_end === "string" ? date_end : null };
}

function list<T>(value: unknown, max: number, parse: (item: unknown) => T | null) {
  if (!Array.isArray(value) || value.length > max) return null;
  const result = value.map(parse);
  return result.some((item) => item === null) ? null : result.filter((item) => item !== null);
}

export function calendarResult(value: unknown) {
  if (!record(value)) return null;
  const { partial, notice, proposal, conflict, source_message_id } = value;
  if (typeof partial !== "boolean" ||
      !(notice === null || notice === "confirm_email_window" || notice === "no_proven_slot") ||
      !(conflict === null || conflict === "busy" || conflict === "clear" || conflict === "unknown") ||
      !(proposal === null || (typeof proposal === "string" && proposal.length <= 1000)) ||
      !(source_message_id === null || (typeof source_message_id === "string" && /^[A-Za-z0-9_-]{1,80}$/.test(source_message_id)))) return null;
  const events = list(value.events, 25, event);
  const slots = list(value.slots, 3, interval);
  const busy = list(value.busy, 50, interval);
  return events && slots && busy ? { events, slots, busy, partial, notice, proposal, conflict, source_message_id } : null;
}

export function calendarError(value: unknown) {
  if (!record(value) || !record(value.detail) || typeof value.detail.code !== "string") return null;
  return ["ambiguous_time", "insufficient", "reconnect", "calendar_availability_required", "gmail_read_required",
    "calendar_unavailable", "forbidden", "not_found", "rate_limited", "busy", "timeout", "invalid_command",
    "calendar_disabled", "unavailable"].includes(value.detail.code) ? value.detail.code : null;
}
