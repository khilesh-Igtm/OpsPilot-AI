"""Deterministic, request-local Gmail workflows using the read-only graph."""

from collections.abc import Callable, Iterable
from datetime import datetime, timedelta
from re import fullmatch
from typing import Literal, Protocol, Self

from pydantic import BaseModel, ConfigDict, Field, JsonValue, SecretStr, model_validator

from app.adapters.gmail import AccessToken, GmailError, GmailReader, Message, Search, Thread
from app.adapters.google_workspace import WorkspaceError
from app.db.ownership import OwnerScope
from app.schemas.llm import (
    AssistantTurn,
    GenerationError,
    GenerationRequest,
    ToolCall,
    ToolTurnRequest,
)
from app.services.auth import utc_now
from app.services.llm import RequestAdmission
from app.services.tool_runner import ToolOperation, ToolRunner
from app.services.tools import ToolPolicy, ToolRegistry

type Action = Literal["unread", "search", "message", "thread", "follow_ups", "draft"]
type Direction = Literal["inbound", "outbound", "unknown"]
type Recommendation = Literal["reply_needed", "awaiting_reply", "review", "none"]

ID_PATTERN = r"^[A-Za-z0-9_-]{1,80}$"
QUERY_PATTERN = r"^[A-Za-z0-9]+(?:[ -][A-Za-z0-9]+)*$"
EXCLUDED = {"DRAFT", "CHAT", "SPAM", "TRASH"}


class GmailRequest(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, hide_input_in_errors=True)

    action: Action
    target: str | None = Field(default=None, pattern=ID_PATTERN, repr=False)
    query: str | None = Field(default=None, max_length=80, pattern=QUERY_PATTERN, repr=False)

    @model_validator(mode="after")
    def parameters_match_action(self) -> Self:
        if (self.action in {"message", "thread", "draft"}) != (self.target is not None) or (
            self.action == "search"
        ) != (self.query is not None):
            raise ValueError("Parameters do not match the Gmail action")
        return self


class Evidence(BaseModel):
    message_id: str
    thread_id: str | None
    timestamp: datetime | None
    subject: str = Field(repr=False)
    excerpt: str = Field(repr=False)
    direction: Direction
    unread: bool
    important: bool
    recommendation: Recommendation = "none"


class GmailResult(BaseModel):
    items: list[Evidence] = Field(default_factory=list, repr=False)
    partial: bool = False
    draft: str | None = Field(default=None, repr=False)


class _NoArgs(BaseModel):
    pass


class _Target(BaseModel):
    id: str = Field(pattern=ID_PATTERN, repr=False)


class _Receipt(BaseModel):
    count: int


class GmailAccess(Protocol):
    async def access_token(
        self,
        scope: OwnerScope,
        capability: Literal["gmail_readonly"],
        *,
        rejected: SecretStr | None = None,
    ) -> SecretStr: ...


def _address(value: str) -> str:
    return (
        value.casefold()
        if fullmatch(r"[A-Za-z0-9.!#$%&'*+/=?^_`{|}~-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}", value)
        else ""
    )


def _direction(message: Message, mailbox: str) -> Direction:
    sender, recipient = _address(message.sender), _address(message.recipient)
    if mailbox and sender and recipient and sender != recipient:
        if sender == mailbox and "SENT" in message.labels:
            return "outbound"
        if recipient == mailbox and "SENT" not in message.labels:
            return "inbound"
    return "unknown"


def _evidence(message: Message, mailbox: str, thread_id: str | None = None) -> Evidence:
    return Evidence(
        message_id=message.id,
        thread_id=thread_id or message.thread_id,
        timestamp=message.timestamp,
        subject=message.subject,
        excerpt=message.excerpt,
        direction=_direction(message, mailbox),
        unread="UNREAD" in message.labels,
        important=bool(message.labels & {"IMPORTANT", "STARRED"}),
    )


def _messages(thread: Thread) -> list[Message]:
    return [message for message in thread.messages if not (message.labels & EXCLUDED)]


def _latest(thread: Thread) -> Message | None:
    candidates = _messages(thread)
    if thread.partial or not candidates or any(item.timestamp is None for item in candidates):
        return None
    latest = max(item.timestamp for item in candidates if item.timestamp is not None)
    tied = [item for item in candidates if item.timestamp == latest]
    return tied[0] if len(tied) == 1 else None


def _recommend(thread: Thread, mailbox: str, cutoff: datetime) -> Evidence | None:
    latest = _latest(thread)
    if latest is None or latest.timestamp is None:
        return None
    evidence = _evidence(latest, mailbox, thread.id)
    other = latest.sender if evidence.direction == "inbound" else latest.recipient
    if (
        evidence.direction == "unknown"
        or evidence.timestamp is None
        or latest.labels & {"CATEGORY_PROMOTIONS", "CATEGORY_SOCIAL", "CATEGORY_UPDATES"}
        or any(
            word in other.casefold().split("@")[0]
            for word in ("no-reply", "noreply", "mailer-daemon")
        )
    ):
        evidence.recommendation = "review"
    elif latest.timestamp <= cutoff:
        evidence.recommendation = (
            "reply_needed" if evidence.direction == "inbound" else "awaiting_reply"
        )
    return evidence


def _priority(items: Iterable[Evidence]) -> list[Evidence]:
    return sorted(
        items,
        key=lambda item: (item.important, item.unread, item.timestamp is not None, item.timestamp),
        reverse=True,
    )


class GmailService:
    def __init__(self, reader: GmailReader, workspace: GmailAccess, follow_up_hours: int) -> None:
        self._reader = reader
        self._workspace = workspace
        self._wait = timedelta(hours=follow_up_hours)
        self._admission = RequestAdmission(
            timeout_seconds=12, concurrency=3, user_requests_per_minute=8, requests_per_minute=30
        )
        self._runner = ToolRunner(ToolRegistry(), max_output_tokens=32)

    async def run(
        self,
        scope: OwnerScope,
        email: str,
        command: GmailRequest,
        *,
        operations: list[ToolOperation] | None = None,
    ) -> GmailResult:
        async with self._admission.admission(scope.user_id) as deadline:

            async def token(rejected: SecretStr | None) -> SecretStr:
                return await self._workspace.access_token(
                    scope, "gmail_readonly", rejected=rejected
                )

            return await self._workflow(token, _address(email), command, deadline, operations)

    async def _workflow(
        self,
        token: AccessToken,
        mailbox: str,
        command: GmailRequest,
        deadline: float,
        operations: list[ToolOperation] | None,
    ) -> GmailResult:
        registry = ToolRegistry(timeout_seconds=10)
        result = GmailResult()
        candidates: Search | None = None
        failure: GmailError | WorkspaceError | None = None
        action = command.action

        async def search(_: _NoArgs) -> _Receipt:
            nonlocal candidates, failure
            query = "newer_than:30d"
            if action == "unread":
                query += " in:inbox is:unread"
            elif command.query:
                query += f' "{command.query}"'
            try:
                candidates = await self._reader.search(token, query)
            except (GmailError, WorkspaceError) as error:
                failure = error
                raise
            result.partial = candidates.partial or any(
                thread.partial for thread in candidates.threads
            )
            if action != "follow_ups":
                result.items = _priority(
                    _evidence(message, mailbox, thread.id)
                    for thread in candidates.threads
                    for message in _messages(thread)
                    if action != "unread" or {"INBOX", "UNREAD"} <= message.labels
                )[:8]
                if sum(len(_messages(thread)) for thread in candidates.threads) > 8:
                    result.partial = True
            return _Receipt(count=len(candidates.threads))

        async def message(args: _Target) -> _Receipt:
            nonlocal failure
            try:
                item = await self._reader.message(token, args.id)
                if item.labels & EXCLUDED:
                    raise GmailError("not_found")
            except (GmailError, WorkspaceError) as error:
                failure = error
                raise
            result.items = [_evidence(item, mailbox)]
            return _Receipt(count=1)

        async def thread(args: _Target) -> _Receipt:
            nonlocal failure
            try:
                found = await self._reader.thread(token, args.id)
            except (GmailError, WorkspaceError) as error:
                failure = error
                raise
            messages = _messages(found)
            result.partial = found.partial or len(messages) > 5
            result.items = [_evidence(item, mailbox, found.id) for item in messages[-5:]]
            latest = _latest(found)
            if (
                action == "draft"
                and latest is not None
                and _direction(latest, mailbox) == "inbound"
            ):
                result.draft = (
                    f"Re: {latest.subject or '(no subject)'}\n\n"
                    "Hi, thanks for your message. I’m following up on this thread. "
                    "Could you confirm the next step?\n\nThanks"
                )
            return _Receipt(count=len(result.items))

        async def follow_ups(_: _NoArgs) -> _Receipt:
            nonlocal failure
            assert candidates is not None
            result.partial = candidates.partial or len(candidates.threads) > 3
            cutoff = utc_now() - self._wait
            for candidate in candidates.threads[:3]:
                try:
                    found = await self._reader.thread(token, candidate.id, full=False)
                except GmailError as error:
                    if error.code in {
                        "not_found",
                        "response_too_large",
                        "invalid_provider_response",
                    }:
                        result.partial = True
                        continue
                    failure = error
                    raise
                except WorkspaceError as error:
                    failure = error
                    raise
                item = _recommend(found, mailbox, cutoff)
                if item is None:
                    result.partial |= bool(found.messages) or found.partial
                elif item.recommendation != "none":
                    result.items.append(item)
            result.items = _priority(result.items)
            return _Receipt(count=len(result.items))

        for name, handler in (("gmail_search", search), ("gmail_follow_ups", follow_ups)):
            registry.register(name, name, _NoArgs, _Receipt, handler, policy=ToolPolicy.READ_ONLY)
        for name, target_handler in (("gmail_message", message), ("gmail_thread", thread)):
            registry.register(
                name, name, _Target, _Receipt, target_handler, policy=ToolPolicy.READ_ONLY
            )

        async def infer(make_request: Callable[[], ToolTurnRequest]) -> AssistantTurn:
            request = make_request()
            if not request.history:
                if action in {"message", "thread", "draft"}:
                    args: dict[str, JsonValue] = {"id": command.target}
                    tool = "gmail_message" if action == "message" else "gmail_thread"
                else:
                    args, tool = {}, "gmail_search"
                return AssistantTurn("", calls=(ToolCall("initial", tool, args),))
            if (
                action == "follow_ups"
                and len(request.history) == 1
                and request.history[0].results[0].output.get("count", 0) != 0
            ):
                return AssistantTurn("", calls=(ToolCall("scan", "gmail_follow_ups", {}),))
            return AssistantTurn("Gmail workflow completed")

        try:
            await self._runner.run(
                GenerationRequest(prompt=action),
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
