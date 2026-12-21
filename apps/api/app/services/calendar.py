"""Deterministic scheduling based on bounded, request-local evidence."""

from collections.abc import Awaitable, Callable, Iterable
from datetime import UTC, date, datetime, time, timedelta
from re import IGNORECASE, findall, search
from typing import Literal, Protocol, Self
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from pydantic import BaseModel, ConfigDict, Field, SecretStr, model_validator

from app.adapters.calendar import (
    EVENT_ID_PATTERN,
    CalendarReader,
    Event,
    Events,
    Interval,
    local_time,
)
from app.adapters.gmail import GmailReader
from app.adapters.google_workspace import Capability, WorkspaceError
from app.adapters.workspace_mcp import WorkspaceReadError
from app.db.ownership import OwnerScope
from app.schemas.llm import (
    AssistantTurn,
    GenerationError,
    GenerationRequest,
    ToolCall,
    ToolTurnRequest,
)
from app.services.llm import RequestAdmission
from app.services.tool_runner import ToolOperation, ToolRunner
from app.services.tools import ToolPolicy, ToolRegistry

type Action = Literal[
    "day",
    "week",
    "upcoming",
    "event",
    "availability",
    "conflicts",
    "slots",
    "proposal",
    "email_proposal",
]
type Tool = Callable[["Arguments"], Awaitable["Receipt"]]
SCHEDULE = {"slots", "proposal", "email_proposal"}


class CalendarRequest(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, hide_input_in_errors=True)

    action: Action
    zone: str = Field(pattern=r"^[A-Za-z0-9_+\-/]{1,64}$")
    day: date | None = None
    target: str | None = Field(default=None, pattern=EVENT_ID_PATTERN, repr=False)
    start: str | None = Field(default=None, pattern=r"^(?:[01][0-9]|2[0-3]):[0-5][0-9]$")
    minutes: int = Field(default=30, ge=15, le=120)
    confirm_window: bool = False

    @model_validator(mode="after")
    def check_parameters(self) -> Self:
        if (
            (self.action == "event") != (self.day is None)
            or (self.action in {"event", "email_proposal"}) != (self.target is not None)
            or (self.action == "conflicts") != (self.start is not None)
            or (self.confirm_window and self.action != "email_proposal")
            or (
                self.action == "email_proposal"
                and self.target is not None
                and len(self.target) > 80
            )
            or (self.day is not None and not 2000 <= self.day.year <= 2100)
        ):
            raise ValueError("Parameters do not match the calendar action")
        try:
            ZoneInfo(self.zone)
        except (ZoneInfoNotFoundError, ValueError):
            raise ValueError("Invalid calendar time zone") from None
        return self


class Slot(BaseModel):
    start: datetime
    end: datetime


class EventSummary(Slot):
    id: str
    title: str = Field(repr=False)
    all_day: bool
    blocks: bool
    recurring: bool
    date_start: date | None
    date_end: date | None


class CalendarResult(BaseModel):
    events: list[EventSummary] = Field(default_factory=list, repr=False)
    busy: list[Slot] = Field(default_factory=list)
    slots: list[Slot] = Field(default_factory=list)
    partial: bool = False
    conflict: Literal["busy", "clear", "unknown"] | None = None
    notice: Literal["confirm_email_window", "no_proven_slot"] | None = None
    proposal: str | None = Field(default=None, repr=False)
    source_message_id: str | None = Field(default=None, repr=False)


class Arguments(BaseModel):
    pass


class Receipt(BaseModel):
    count: int


class CalendarAccess(Protocol):
    async def access_token(
        self, scope: OwnerScope, capability: Capability, *, rejected: SecretStr | None = None
    ) -> SecretStr: ...


def merge_busy(intervals: Iterable[Interval], window: Interval) -> list[Interval]:
    merged: list[Interval] = []
    for item in sorted(intervals):
        start, end = max(item.start, window.start), min(item.end, window.end)
        if start >= end:
            continue
        if merged and start <= merged[-1].end:
            merged[-1] = Interval(merged[-1].start, max(merged[-1].end, end))
        else:
            merged.append(Interval(start, end))
    return merged


def meeting_slots(
    offered: Iterable[Interval], busy: list[Interval], window: Interval, minutes: int
) -> list[Interval]:
    duration = timedelta(minutes=minutes)
    output: list[Interval] = []
    for candidate in merge_busy(offered, window):
        cursor = candidate.start
        for block in busy:
            if block.end <= cursor:
                continue
            if block.start >= candidate.end:
                break
            while cursor + duration <= block.start and len(output) < 3:
                output.append(Interval(cursor, cursor + duration))
                cursor += duration
            cursor = block.end
        while cursor + duration <= candidate.end and len(output) < 3:
            output.append(Interval(cursor, cursor + duration))
            cursor += duration
        if len(output) == 3:
            break
    return output


def email_hint(text: str) -> tuple[date | None, int | None]:
    if not search(r"\b(?:meet(?:ing)?|schedule|call|availability)\b", text, IGNORECASE):
        return None, None
    if search(
        r"\b(?:\d{1,2}:\d{2}|\d{1,2}\s*(?:am|pm)|UTC|GMT|tomorrow|next week)\b", text, IGNORECASE
    ):
        return None, None
    days = set(findall(r"(?<![0-9])\d{4}-\d{2}-\d{2}(?![0-9])", text))
    durations = {
        int(value)
        for value in findall(r"\b([0-9]{1,3})\s*[- ]?\s*min(?:ute)?s?\b", text, IGNORECASE)
    }
    try:
        day = date.fromisoformat(next(iter(days))) if len(days) == 1 else None
    except ValueError:
        day = None
    duration = next(iter(durations)) if len(durations) == 1 else None
    return day, duration if duration is not None and 15 <= duration <= 120 else None


def _summary(event: Event, zone: ZoneInfo) -> EventSummary:
    return EventSummary(
        id=event.id,
        title=event.title,
        all_day=event.all_day,
        blocks=event.blocks,
        recurring=event.recurring,
        date_start=event.date_start,
        date_end=event.date_end,
        start=event.interval.start.astimezone(zone),
        end=event.interval.end.astimezone(zone),
    )


def _present(interval: Interval, zone: ZoneInfo) -> Slot:
    return Slot(start=interval.start.astimezone(zone), end=interval.end.astimezone(zone))


def _window(command: CalendarRequest, zone: ZoneInfo) -> Interval | None:
    if command.day is None:
        return None
    day = command.day
    try:
        if command.start:
            start = local_time(day, time.fromisoformat(command.start), zone)
            return Interval(start, start + timedelta(minutes=command.minutes))
        days = 7 if command.action in {"week", "upcoming"} else 1
        return Interval(
            local_time(day, time(), zone), local_time(day + timedelta(days=days), time(), zone)
        )
    except ValueError:
        raise WorkspaceReadError("ambiguous_time") from None


class CalendarService:
    def __init__(
        self, reader: CalendarReader, workspace: CalendarAccess, gmail: GmailReader | None
    ) -> None:
        self._reader, self._workspace, self._gmail = reader, workspace, gmail
        self._admission = RequestAdmission(
            timeout_seconds=12, concurrency=3, user_requests_per_minute=8, requests_per_minute=30
        )
        self._runner = ToolRunner(ToolRegistry(), max_output_tokens=32)

    async def run(
        self,
        scope: OwnerScope,
        email: str,
        command: CalendarRequest,
        *,
        operations: list[ToolOperation] | None = None,
    ) -> CalendarResult:
        async with self._admission.admission(scope.user_id) as deadline:
            return await self._workflow(scope, email, command, deadline, operations)

    async def _workflow(
        self,
        scope: OwnerScope,
        email: str,
        command: CalendarRequest,
        deadline: float,
        operations: list[ToolOperation] | None,
    ) -> CalendarResult:
        try:
            zone = ZoneInfo(command.zone)
        except (ZoneInfoNotFoundError, ValueError):
            raise WorkspaceReadError("ambiguous_time") from None
        window = _window(command, zone)
        result = CalendarResult()
        registry = ToolRegistry(timeout_seconds=10)
        failure: WorkspaceError | WorkspaceReadError | None = None
        fetched = Events(())
        minutes = command.minutes

        async def events_token(rejected: SecretStr | None) -> SecretStr:
            return await self._workspace.access_token(scope, "calendar_events", rejected=rejected)

        async def availability_token(rejected: SecretStr | None) -> SecretStr:
            try:
                return await self._workspace.access_token(scope, "calendar", rejected=rejected)
            except WorkspaceError as error:
                if error.code == "insufficient":
                    raise WorkspaceReadError("calendar_availability_required") from None
                raise

        async def gmail_token(rejected: SecretStr | None) -> SecretStr:
            try:
                return await self._workspace.access_token(
                    scope, "gmail_readonly", rejected=rejected
                )
            except WorkspaceError as error:
                if error.code == "insufficient":
                    raise WorkspaceReadError("gmail_read_required") from None
                raise

        async def email_context(_: Arguments) -> Receipt:
            nonlocal minutes
            assert command.target is not None and command.day is not None
            if self._gmail is None:
                raise WorkspaceReadError("gmail_read_required")
            message = await self._gmail.message(gmail_token, command.target)
            if message.labels & {"TRASH", "SPAM", "DRAFT", "SENT", "CHAT"}:
                raise WorkspaceReadError("not_found")
            result.source_message_id = message.id
            day, length = email_hint(f"{message.subject} {message.excerpt}")
            if not command.confirm_window and (day != command.day or length is None):
                result.notice = "confirm_email_window"
                return Receipt(count=0)
            if not command.confirm_window and length is not None:
                minutes = length
            return Receipt(count=1)

        async def event_detail(_: Arguments) -> Receipt:
            assert command.target is not None
            result.events = [_summary(await self._reader.event(events_token, command.target), zone)]
            return Receipt(count=1)

        async def list_events(_: Arguments) -> Receipt:
            nonlocal fetched
            assert window is not None
            fetched = await self._reader.events(events_token, window)
            events = sorted(fetched.items, key=lambda event: (event.interval.start, event.id))
            if command.action == "upcoming":
                now = datetime.now(UTC)
                events = [event for event in events if event.interval.start >= now]
            result.events = [_summary(event, zone) for event in events[:25]]
            result.partial = fetched.partial or len(events) > 25
            return Receipt(count=len(events))

        async def availability(_: Arguments) -> Receipt:
            assert window is not None
            busy = merge_busy((event.interval for event in fetched.items if event.blocks), window)
            result.busy = [_present(item, zone) for item in busy]
            if command.action == "conflicts":
                result.conflict = "busy" if busy else "unknown"
                if not busy and not fetched.partial:
                    matches = await self._reader.suggestions(
                        availability_token, email, window, minutes
                    )
                    if any(
                        slot.start <= window.start and slot.end >= window.end for slot in matches
                    ):
                        result.conflict = "clear"
            elif command.action in SCHEDULE:
                # Positive provider evidence is required, even if the agenda is complete.
                future = Interval(
                    max(window.start, datetime.now(UTC).replace(microsecond=0)), window.end
                )
                proposed = (
                    meeting_slots(
                        await self._reader.suggestions(availability_token, email, future, minutes),
                        busy,
                        future,
                        minutes,
                    )
                    if future.end - future.start >= timedelta(minutes=minutes)
                    else []
                )
                result.slots = [_present(item, zone) for item in proposed]
                if not proposed:
                    result.notice = "no_proven_slot"
                elif command.action in {"proposal", "email_proposal"}:
                    first = result.slots[0]
                    start = first.start.isoformat(sep=" ", timespec="minutes")
                    end = first.end.isoformat(sep=" ", timespec="minutes")
                    result.proposal = (
                        f"Would {start} to {end} work for a {minutes}-minute meeting? "
                        "Please confirm your availability."
                    )
            return Receipt(count=len(result.slots) or len(busy))

        def register(name: str, handler: Tool) -> None:
            async def guarded(args: Arguments) -> Receipt:
                nonlocal failure
                try:
                    return await handler(args)
                except (WorkspaceError, WorkspaceReadError) as error:
                    failure = error
                    raise

            registry.register(name, name, Arguments, Receipt, guarded, policy=ToolPolicy.READ_ONLY)

        for name, handler in (
            ("calendar_list_events", list_events),
            ("calendar_get_event", event_detail),
            ("calendar_availability", availability),
            ("calendar_conflicts", availability),
            ("calendar_slots", availability),
            ("calendar_email_context", email_context),
        ):
            register(name, handler)

        steps = {
            "event": ("calendar_get_event",),
            "availability": ("calendar_list_events", "calendar_availability"),
            "conflicts": ("calendar_list_events", "calendar_conflicts"),
            "slots": ("calendar_list_events", "calendar_slots"),
            "proposal": ("calendar_list_events", "calendar_slots"),
            "email_proposal": ("calendar_email_context", "calendar_list_events", "calendar_slots"),
        }.get(command.action, ("calendar_list_events",))

        async def infer(make_request: Callable[[], ToolTurnRequest]) -> AssistantTurn:
            request = make_request()
            done = len(request.history)
            if done == len(steps) or (
                command.action == "email_proposal"
                and done == 1
                and request.history[0].results[0].output.get("count") != 1
            ):
                return AssistantTurn("Calendar workflow completed")
            return AssistantTurn("", calls=(ToolCall(str(done + 1), steps[done], {}),))

        try:
            await self._runner.run(
                GenerationRequest(prompt=command.action),
                infer,
                deadline=deadline,
                registry=registry,
                operations=operations,
            )
        except GenerationError:
            if failure is not None:
                raise failure from None
            raise
        return result
