"""Typed primary-calendar projections from Google's read-only MCP tools."""

from dataclasses import dataclass, field
from datetime import UTC, date, datetime, time, timedelta
from re import fullmatch
from typing import Protocol
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

import httpx2

from app.adapters.gmail_content import excerpt
from app.adapters.workspace_mcp import (
    AccessToken,
    WorkspaceMCP,
    WorkspaceReadError,
    read_list,
    read_object,
)

MCP_URL = "https://calendarmcp.googleapis.com/mcp/v1self"
EVENT_ID_PATTERN = r"^[A-Za-z0-9_-]{1,256}$"


@dataclass(frozen=True, slots=True, order=True)
class Interval:
    start: datetime
    end: datetime


@dataclass(frozen=True, slots=True)
class Event:
    id: str
    interval: Interval
    all_day: bool
    blocks: bool
    title: str = field(repr=False)
    recurring: bool = False
    date_start: date | None = None
    date_end: date | None = None


@dataclass(frozen=True, slots=True)
class Events:
    items: tuple[Event, ...]
    partial: bool = False


class CalendarReader(Protocol):
    async def events(self, token: AccessToken, window: Interval) -> Events: ...
    async def event(self, token: AccessToken, event_id: str) -> Event: ...
    async def suggestions(
        self, token: AccessToken, email: str, window: Interval, minutes: int
    ) -> tuple[Interval, ...]: ...


def local_time(day: date, clock: time, zone: ZoneInfo) -> datetime:
    wall = datetime.combine(day, clock)
    candidates = {
        instant
        for fold in (0, 1)
        if (instant := wall.replace(tzinfo=zone, fold=fold).astimezone(UTC))
        .astimezone(zone)
        .replace(tzinfo=None)
        == wall
    }
    if len(candidates) != 1:
        raise ValueError("Ambiguous or nonexistent local time")
    return candidates.pop()


def _boundary(value: object, zone: object) -> tuple[datetime, date | None]:
    point = read_object(value)
    if isinstance(raw := point.get("date"), str) and point.get("dateTime") is None:
        if not fullmatch(r"[0-9]{4}-[0-9]{2}-[0-9]{2}", raw):
            raise ValueError
        day = date.fromisoformat(raw)
        name = point.get("timeZone") or zone
        if not isinstance(name, str) or len(name) > 64:
            raise ValueError
        return local_time(day, time(), ZoneInfo(name)), day
    if isinstance(raw := point.get("dateTime"), str) and point.get("date") is None:
        if len(raw) > 45 or not fullmatch(
            r"\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(?:\.\d{1,9})?(?:Z|[+-]\d{2}:\d{2})", raw
        ):
            raise ValueError
        return datetime.fromisoformat(raw).astimezone(UTC), None
    raise ValueError


def _event(data: dict[str, object], zone: object) -> Event:
    start, first_day = _boundary(data.get("start"), zone)
    end, last_day = _boundary(data.get("end"), zone)
    event_id, title = data.get("id"), data.get("summary")
    status = data.get("status", "confirmed")
    availability = data.get("availability", "AVAILABILITY_UNSPECIFIED")
    transparency = data.get("transparency", "opaque")
    if (
        start >= end
        or (first_day is None) != (last_day is None)
        or not isinstance(event_id, str)
        or not fullmatch(EVENT_ID_PATTERN, event_id)
        or status not in ("confirmed", "tentative")
        or availability
        not in ("AVAILABILITY_UNSPECIFIED", "AVAILABILITY_FREE", "AVAILABILITY_BUSY")
        or transparency not in ("opaque", "transparent")
    ):
        raise ValueError
    blocks = availability == "AVAILABILITY_BUSY" or (
        availability == "AVAILABILITY_UNSPECIFIED" and transparency == "opaque"
    )
    return Event(
        event_id,
        Interval(start, end),
        first_day is not None,
        blocks,
        excerpt(title, 160) if isinstance(title, str) else "",
        bool(data.get("recurringEventId") or data.get("recurrence")),
        first_day,
        last_day,
    )


def _query_window(window: Interval) -> dict[str, object]:
    # UTC wall times and an explicit zone avoid ambiguity around offset transitions.
    return {
        "startTime": window.start.astimezone(UTC)
        .replace(tzinfo=None)
        .isoformat(timespec="seconds"),
        "endTime": window.end.astimezone(UTC).replace(tzinfo=None).isoformat(timespec="seconds"),
        "timeZone": "UTC",
    }


class GoogleCalendar:
    def __init__(self, client: httpx2.AsyncClient) -> None:
        self._mcp = WorkspaceMCP(
            client, MCP_URL, frozenset({"list_events", "get_event", "suggest_time"})
        )

    async def events(self, token: AccessToken, window: Interval) -> Events:
        cursor = ""
        seen: set[str] = set()
        items: dict[str, Event] = {}
        partial = False
        for index in range(2):
            try:
                page = await self._mcp.call(
                    token,
                    "list_events",
                    {
                        **_query_window(window),
                        "calendarId": "primary",
                        "pageSize": 25,
                        "pageToken": cursor,
                        "orderBy": "startTime",
                        "eventType": [
                            "DEFAULT",
                            "OUT_OF_OFFICE",
                            "FOCUS_TIME",
                            "FROM_GMAIL",
                            "WORKING_LOCATION",
                            "BIRTHDAY",
                        ],
                    },
                )
            except WorkspaceReadError as error:
                if index and error.code in (
                    "unavailable",
                    "response_too_large",
                    "invalid_provider_response",
                ):
                    return Events(tuple(items.values()), partial=True)
                raise
            if page.get("accessRole") in ("none", "freeBusyReader"):
                raise WorkspaceReadError("calendar_unavailable")
            raw_items = read_list(page.get("events", []))
            if len(raw_items) > 25:
                raise WorkspaceReadError("invalid_provider_response")
            for raw in raw_items:
                try:
                    data = read_object(raw)
                    if data.get("status") == "cancelled":
                        continue
                    item = _event(data, page.get("timeZone"))
                    # A series master is not proof that occurrences were expanded.
                    if data.get("recurrence"):
                        partial = True
                        continue
                    if item.interval.start < window.end and window.start < item.interval.end:
                        if item.id in items and items[item.id] != item:
                            partial = True
                        items.setdefault(item.id, item)
                except (WorkspaceReadError, ValueError, OverflowError, ZoneInfoNotFoundError):
                    partial = True
            next_page = page.get("nextPageToken", "")
            partial |= bool(page.get("omittedContent"))
            if not isinstance(next_page, str) or len(next_page) > 2048 or next_page in seen:
                return Events(tuple(items.values()), partial=True)
            cursor = next_page
            if not cursor:
                break
            seen.add(cursor)
        return Events(tuple(items.values()), partial or bool(cursor))

    async def event(self, token: AccessToken, event_id: str) -> Event:
        if not fullmatch(EVENT_ID_PATTERN, event_id):
            raise WorkspaceReadError("not_found")
        data = await self._mcp.call(
            token, "get_event", {"calendarId": "primary", "eventId": event_id}
        )
        if data.get("id") != event_id or data.get("status") == "cancelled":
            raise WorkspaceReadError("not_found")
        try:
            start = read_object(data.get("start"))
            end = read_object(data.get("end"))
            zone = data.get("timeZone") or start.get("timeZone") or end.get("timeZone")
            if zone is None and isinstance(day := start.get("date"), str):
                if not fullmatch(r"\d{4}-\d{2}-\d{2}", day):
                    raise ValueError
                noon = datetime.combine(date.fromisoformat(day), time(12), UTC)
                # get_event can omit zones on date-only values. Resolve the primary
                # calendar's timezone from one bounded list page.
                page = await self._mcp.call(
                    token,
                    "list_events",
                    {
                        **_query_window(Interval(noon, noon + timedelta(hours=1))),
                        "calendarId": "primary",
                        "pageSize": 1,
                    },
                )
                zone = page.get("timeZone")
            return _event(data, zone)
        except (ValueError, OverflowError, ZoneInfoNotFoundError):
            raise WorkspaceReadError("invalid_provider_response") from None

    async def suggestions(
        self, token: AccessToken, email: str, window: Interval, minutes: int
    ) -> tuple[Interval, ...]:
        page = await self._mcp.call(
            token,
            "suggest_time",
            {
                **_query_window(window),
                "attendeeEmails": [email],
                "durationMinutes": minutes,
                "preferences": {"pageSize": 10, "excludeWeekends": False},
            },
        )
        if read_list(page.get("omittedAttendees", [])):
            raise WorkspaceReadError("calendar_unavailable")
        slots = read_list(page.get("timeSlots", []))
        if len(slots) > 10:
            raise WorkspaceReadError("invalid_provider_response")
        try:
            offered = []
            for raw in slots:
                slot = read_object(raw)
                start, first = _boundary(slot.get("start"), None)
                end, last = _boundary(slot.get("end"), None)
                if (
                    first is not None
                    or last is not None
                    or not window.start <= start < end <= window.end
                ):
                    raise ValueError
                offered.append(Interval(start, end))
            return tuple(offered)
        except (ValueError, OverflowError, ZoneInfoNotFoundError):
            raise WorkspaceReadError("invalid_provider_response") from None
