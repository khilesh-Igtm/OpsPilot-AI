import { CALENDAR, calendarResult, type CalendarAction } from "./calendar-contract";
import { GMAIL, gmailResult, type GmailAction } from "./gmail-contract";

type VoiceCommand =
  | { route: typeof GMAIL; body: { action: GmailAction; query?: string } }
  | { route: typeof CALENDAR; body: {
      action: CalendarAction; zone: string; day: string; target?: string; confirm_window?: boolean;
    } };

export type VoiceResult =
  | { kind: "gmail"; data: NonNullable<ReturnType<typeof gmailResult>> }
  | { kind: "calendar"; data: NonNullable<ReturnType<typeof calendarResult>> };

export const voicePrompt = "Try “Summarize unread”, “Find follow-ups”, “Search Gmail for project”, “Today’s agenda”, “Upcoming meetings” or “Find meeting slots”.";

function localDate(date: Date) {
  return [date.getFullYear(), date.getMonth() + 1, date.getDate()]
    .map((part) => String(part).padStart(2, "0")).join("-");
}

export function voiceCommand(
  transcript: string,
  context: { target: string | null; day: string; confirmed: boolean },
  now = new Date(),
  zone = Intl.DateTimeFormat().resolvedOptions().timeZone,
): VoiceCommand | string {
  const input = transcript.trim().replace(/[.!?]$/, "").replaceAll("’", "'").replace(/\s+/g, " ");
  const phrase = input.toLowerCase();
  if (phrase === "summarize unread" || phrase === "summarize unread emails") {
    return { route: GMAIL, body: { action: "unread" } };
  }
  if (phrase === "find follow-ups" || phrase === "find follow ups") {
    return { route: GMAIL, body: { action: "follow_ups" } };
  }
  const query = /^search gmail for ([a-z0-9]+(?:[ -][a-z0-9]+)*)$/i.exec(input)?.[1];
  if (query && query.length <= 80) return { route: GMAIL, body: { action: "search", query } };

  const today = localDate(now);
  const tomorrow = localDate(new Date(now.getFullYear(), now.getMonth(), now.getDate() + 1));
  if (phrase === "today's agenda" || phrase === "show today's agenda") {
    return { route: CALENDAR, body: { action: "day", day: today, zone } };
  }
  if (phrase === "tomorrow's agenda" || phrase === "show tomorrow's agenda") {
    return { route: CALENDAR, body: { action: "day", day: tomorrow, zone } };
  }
  if (phrase === "weekly agenda" || phrase === "upcoming meetings") {
    return { route: CALENDAR, body: { action: phrase === "weekly agenda" ? "week" : "upcoming", day: today, zone } };
  }
  if (phrase === "find meeting slots" || phrase === "draft reply with available times") {
    if (!/^\d{4}-\d{2}-\d{2}$/.test(context.day)) return "Choose a meeting date.";
    if (phrase === "find meeting slots") {
      return { route: CALENDAR, body: { action: "slots", day: context.day, zone } };
    }
    if (!context.target) return "Select an incoming Gmail message before requesting a scheduling reply.";
    return { route: CALENDAR, body: {
      action: "email_proposal", day: context.day, zone, target: context.target, confirm_window: context.confirmed,
    } };
  }
  return `Edit the transcript to use a supported read or proposal command. ${voicePrompt}`;
}

export function voiceResult(command: VoiceCommand, payload: unknown): VoiceResult | null {
  if (command.route === GMAIL) {
    const data = gmailResult(payload);
    return data && { kind: "gmail", data };
  }
  const data = calendarResult(payload);
  return data && { kind: "calendar", data };
}

export function spokenSummary(result: VoiceResult): string {
  const evidence = result.data.partial ? " Results are partial." : "";
  if (result.kind === "gmail") {
    return `Gmail returned ${result.data.items.length} matching messages in the checked results.${evidence}`;
  }
  const { notice, proposal, slots, events } = result.data;
  if (notice === "confirm_email_window") return "Confirm the date and meeting duration on screen before trying again.";
  if (notice === "no_proven_slot") return `No meeting slot could be verified for this date.${evidence}`;
  if (proposal) return `A local reply proposal is ready to review. It has not been sent.${evidence}`;
  if (slots.length) return `Calendar returned ${slots.length} suggested meeting times on your calendar.${evidence}`;
  return `Calendar returned ${events.length} events in the checked results.${evidence}`;
}

export function speechCue(result: VoiceResult) {
  if (result.kind === "gmail") return "gmail_results";
  if (result.data.notice === "confirm_email_window") return "confirm_window";
  if (result.data.notice === "no_proven_slot") return "no_slots";
  if (result.data.proposal) return "reply_ready";
  if (result.data.slots.length) return "slots";
  return "calendar_results";
}
