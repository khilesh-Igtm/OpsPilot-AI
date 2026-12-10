# Read-only Calendar workflows

Status: accepted for controlled testing.

Use Calendar MCP `list_events` and `get_event` with `calendar.events.readonly` for primary calendar evidence and `suggest_time` with the existing `calendar.freebusy` scope to verify candidate slots. These tools are supported by the self endpoint. Both permissions retain separate flags in the encrypted Workspace grant. The browser cannot choose a calendar, attendee identity or provider tool. [Event listing](https://developers.google.com/workspace/calendar/api/v3/reference/mcp/tools_list/list_events) · [Event retrieval](https://developers.google.com/workspace/calendar/api/v3/reference/mcp/tools_list/get_event) · [Suggested time](https://developers.google.com/workspace/calendar/api/v3/reference/mcp/tools_list/suggest_time)

The existing request-local LangGraph executes a short deterministic plan. An optional Gmail node narrows scheduling using bounded date and duration hints. The user confirms ambiguous context in the UI. Event titles and messages remain inert, and proposal text is a local template over verified times.

Alternatives considered include REST `events.list` with `singleEvents=true` and REST `freeBusy`. MCP covers the read methods and the positive availability check. Direct REST would create a second policy and transport surface subject to the Workspace AI Tools Addendum. No REST fallback is configured. Agenda output marks unexpanded series evidence as partial. A later change to recurrence coverage requires live provider evidence and policy review.

We use UTC interval math and an explicit IANA display zone. This avoids comparing ambiguous wall times and preserves real durations on DST transitions. A positive slot applies only to the authenticated user’s calendar at the time of the read. It is neither a reservation nor confirmation of other attendees.

The Phase 3.2 data-use gate applies to Calendar and combined workflows. The service receives no Gemini provider or checkpointer. See [Calendar setup](../CALENDAR_SETUP.md) for cases, limits and deployment verification.
