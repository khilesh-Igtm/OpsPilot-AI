import { expect, test } from "@playwright/test";

import { spokenSummary, voiceCommand } from "../app/account/voice-command";

const day = "2026-03-07";
const context = { day, target: "synthetic-message", confirmed: true };
const now = new Date(2026, 2, 7, 23, 30);

test("allowlists commands and preserves the selected message and calendar date", () => {
  expect(voiceCommand("  Summarize unread. ", context)).toMatchObject({ body: { action: "unread" } });
  expect(voiceCommand("Search Gmail for Project Alpha", context)).toMatchObject({
    body: { action: "search", query: "Project Alpha" },
  });
  expect(voiceCommand("Tomorrow’s agenda", context, now, "America/New_York")).toMatchObject({
    body: { action: "day", day: "2026-03-08", zone: "America/New_York" },
  });
  expect(voiceCommand("Draft reply with available times", context, now, "UTC")).toMatchObject({
    body: { action: "email_proposal", day, zone: "UTC", target: "synthetic-message", confirm_window: true },
  });
  expect(voiceCommand("Draft reply with available times", { ...context, target: null })).toContain("Select an incoming");
  expect(voiceCommand("Find meeting slots", { ...context, day: "" })).toBe("Choose a meeting date.");
  for (const input of ["Send email", "Approve and execute", "Cancel the meeting", "Search Gmail for from:a@example.test"]) {
    expect(typeof voiceCommand(input, context)).toBe("string");
  }
});

test("speech omits private Workspace evidence and describes incomplete results", () => {
  const result = spokenSummary({ kind: "gmail", data: {
    items: [{
      message_id: "synthetic-id", thread_id: null, timestamp: null, subject: "Private subject",
      excerpt: "Private body", direction: "inbound", unread: false, important: false, recommendation: "review",
    }],
    partial: true, draft: "Private draft",
  } });
  expect(result).toBe("Gmail returned 1 matching messages in the checked results. Results are partial.");
  expect(spokenSummary({ kind: "calendar", data: {
    events: [], slots: [], busy: [], partial: false, notice: "confirm_email_window",
    conflict: null, proposal: null, source_message_id: null,
  } })).toContain("Confirm the date");
});
