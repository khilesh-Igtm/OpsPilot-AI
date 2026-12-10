# Calendar agent setup and verification

Phase 3.3 adds bounded, primary-calendar reads to the account page. Proposals stay in the browser for review. Gmail handoff requires both agents and the corresponding permissions.

## Enable the APIs and permissions

1. In the existing **Workspace** Google Cloud project, enable Calendar API (`calendar-json.googleapis.com`) and Calendar MCP API (`calendarmcp.googleapis.com`). Use the agentic Workspace OAuth client and its existing callback. Add `https://www.googleapis.com/auth/calendar.events.readonly` in Data Access and keep `calendar.freebusy` and any authorized Gmail scopes. Use a dedicated test identity. [Google Calendar MCP setup](https://developers.google.com/workspace/calendar/api/guides/configure-mcp-server) · [Workspace setup](WORKSPACE_SETUP.md)
2. Put `OPSPILOT_CALENDAR_AGENT_ENABLED=true` in the root `.env` for Compose. Set `OPSPILOT_GMAIL_AGENT_ENABLED=true` for the mailbox handoff and keep the existing Workspace credentials and token key.
3. Run the following commands from the repo root. Revision `0007_calendar_events` adds a false-default event-read flag. Existing rows keep their original scopes and encrypted tokens. Rollback on a disposable database cancels pending event-read consents and marks affected grants for reconnect.

```powershell
docker compose up -d --wait db
docker compose run --rm --no-deps --build api .venv/bin/alembic upgrade head
docker compose up -d --build --wait api
npm --prefix apps/web run dev -- --hostname 127.0.0.1
```

## Opt-in live smoke test

1. Prepare synthetic data on a dedicated Google account. Include a busy timed event, a transparent event, an all-day event, and a recurring series with a modified or cancelled instance. Include an inbound test email containing an explicit ISO date and duration, such as “Can we meet 2026-12-16 for 30 minutes?” Use a future date in your own test.
2. Sign in, connect **Calendar availability**, then choose **Grant Calendar event read access**. Verify existing Gmail and availability grants still show connected.
3. Set the reference date and IANA time zone. Run **Daily agenda**, **Weekly agenda**, **Upcoming meetings**, and **View event**. Compare results to the test calendar, including the occurrence date and exclusive end date of all-day events. Try a conflict check across a known busy interval and an ambiguous local time on a DST transition.
4. Run **Find meeting slots** and **Draft meeting proposal**. Confirm proposed slots avoid known busy events. From Gmail unread results choose **Plan a meeting**. Set the date and run **Draft reply with available times**. Try an ambiguous message. Confirm it requests the date and duration before checking time. Verify Calendar and Gmail show the same records and counts before and after the smoke.
5. Revoke the grant on the dedicated account and verify reconnect guidance. After reconnect, verify from a different unconnected app session that the same IDs are unavailable. Use test identities and sanitized HTTP status and error codes for debugging.

## Request flow and file responsibilities

| File | Responsibility |
| --- | --- |
| `app/adapters/calendar.py` | Read-only MCP tool mapping, pagination, typed primary event and candidate projections |
| `app/adapters/workspace_mcp.py` | Shared HTTP limits, JSON-RPC correlation, response sizing and single bounded retry |
| `app/services/calendar.py` | Typed commands, deterministic LangGraph tool selection, interval algorithm and local proposals |
| `app/services/workspace.py` | Session-derived owner grants and encrypted refresh, preserving earlier scopes |
| `app/api/calendar.py` and `apps/web/app/api/v1/calendar/workflows/route.ts` | Authenticated JSON API, same-origin proxy, no-store and sanitized errors |
| `apps/web/app/account/calendar-panel.tsx` | Agenda, conflict and scheduling controls, calendar permissions guidance, and editable local proposal |

Session and CSRF validation precede the request-local graph. Tools resolve the required permission from the owner’s grant before each network call. For a Gmail handoff, the graph retrieves one message from the signed-in mailbox and checks for a unique ISO date matching the user-selected date and a bounded duration. Other dates, relative wording, clock times and conflicting hints require the user to confirm their own date and duration. Only command identifiers and completion counts enter graph state. No mail or calendar data reaches Gemini, checkpoint storage, or tracing. Descriptions, attendees and conference URLs are discarded by the event projection.

## Scheduling and limits

- Agenda checks one or seven local dates. Event scans are limited to two pages of 25, and responses return up to 25 event summaries. Timed events use UTC instants internally; all-day events use the calendar’s zone and an exclusive end date. Input times in a DST gap or repeated hour need clarification.
- Busy intervals are clipped to the requested window and merged. Transparent and cancelled events do not block time. Expanded recurring occurrences count as individual events. If the provider supplies a series master, malformed event, repeated cursor, or additional page, the agenda is marked partial. Series masters do not stand in for occurrences. Google’s availability result is required for positive slot suggestions.
- `suggest_time` checks only the authenticated account email with the existing `calendar.freebusy` grant. Local code intersects those positive windows with the requested range, removes known busy time and returns up to three nonoverlapping slots. A partial event scan cannot prove that an interval is free. An omitted calendar, absent scope or unconfirmed slot is shown separately. A draft asks the recipient to confirm their own availability.
- Limits are per process. Three concurrent workflows, eight per owner per minute, 30 per minute total, 12 seconds per workflow, 2.5 seconds and 256 KiB per MCP attempt. A 401 triggers at most one fenced refresh, selected 5xx responses get a single jittered retry, and 429 provides a bounded Retry-After. Provider denials receive no fallback transport.

For 403, check scope, MCP enablement and administrator settings. For 409 reconnect after Google revocation. For partial agendas, shorten the window and inspect the same day in Google Calendar. For apparently free slots, check both the selected time zone and positive provider evidence. Tests use synthetic HTTP and mailbox fixtures. To rerun integration tests use the disposable Compose commands in [Gmail setup](GMAIL_SETUP.md#automated-verification).

## Interview questions

1. **Why keep two Calendar scopes?** The MCP event tools need event-read permission. The scheduling tool accepts the narrower availability scope already stored in the Workspace grant.
2. **How do you avoid offering a slot during a conflict?** Intersect positive provider windows with the user’s range, subtract clipped and merged busy intervals, then allocate complete durations.
3. **How do you handle recurring and all-day events?** Expanded occurrences carry separate intervals. Unexpanded series make the agenda partial. Date-only boundaries use local midnight and an exclusive end date.
4. **What can an email change?** Its text can suggest a bounded duration for the date selected in the UI. Ambiguous text stops before the Calendar lookup until the user confirms. Authorization and routing come from server policy.
5. **Why omit participant availability?** This workflow can prove availability only for its configured account. A local draft asks the recipient to confirm their own calendar.
