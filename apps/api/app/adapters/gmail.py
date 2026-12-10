"""Fixed, read-only Google Gmail MCP transport."""

from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from re import fullmatch
from typing import Protocol

import httpx2

from app.adapters.gmail_content import excerpt, html_excerpt, mime_excerpt
from app.adapters.workspace_mcp import AccessToken as AccessToken
from app.adapters.workspace_mcp import WorkspaceMCP, WorkspaceReadError, read_list, read_object

GmailError = WorkspaceReadError

MCP_URL = "https://gmailmcp.googleapis.com/mcp/v1self"
MAX_THREAD_MESSAGES = 20


@dataclass(frozen=True, slots=True)
class Message:
    id: str
    timestamp: datetime | None
    labels: frozenset[str]
    sender: str = field(repr=False)
    recipient: str = field(repr=False)
    subject: str = field(repr=False)
    excerpt: str = field(repr=False)
    thread_id: str | None = None


@dataclass(frozen=True, slots=True)
class Thread:
    id: str
    messages: tuple[Message, ...]
    partial: bool


@dataclass(frozen=True, slots=True)
class Search:
    threads: tuple[Thread, ...]
    partial: bool


class GmailReader(Protocol):
    async def search(self, token: AccessToken, query: str) -> Search: ...
    async def message(self, token: AccessToken, message_id: str) -> Message: ...
    async def thread(self, token: AccessToken, thread_id: str, *, full: bool = True) -> Thread: ...


def _string(value: object) -> str:
    return value if isinstance(value, str) else ""


def _id(value: object) -> str:
    if not isinstance(value, str) or not fullmatch(r"[A-Za-z0-9_-]{1,80}", value):
        raise GmailError("invalid_provider_response")
    return value


def _timestamp(value: object) -> datetime | None:
    try:
        if isinstance(value, str) and fullmatch(r"[0-9]{1,14}", value):
            return datetime(1970, 1, 1, tzinfo=UTC) + timedelta(milliseconds=int(value))
    except OverflowError:
        pass
    # Direction and elapsed-time decisions never use a sender-controlled Date header.
    return None


def _message(data: dict[str, object]) -> Message:
    recipients = read_list(data.get("toRecipients", []))
    recipient = _string(recipients[0]) if len(recipients) == 1 else ""
    recipients_count = len(recipients) + sum(
        len(read_list(data.get(key, []))) for key in ("ccRecipients", "bccRecipients")
    )
    labels = frozenset(_string(label) for label in read_list(data.get("labelIds", [])))
    body = (
        excerpt(_string(data.get("plaintextBody")))
        or html_excerpt(_string(data.get("htmlBody")))
        or mime_excerpt(_string(data.get("raw")))
        or excerpt(_string(data.get("snippet")))
    )
    thread_id = data.get("threadId")
    return Message(
        _id(data.get("id")),
        _timestamp(data.get("internalDate")),
        labels,
        excerpt(_string(data.get("sender")), 320),
        excerpt(recipient, 320) if recipients_count == 1 else "",
        excerpt(_string(data.get("subject")), 160),
        body,
        _id(thread_id) if thread_id is not None else None,
    )


def _thread(data: dict[str, object]) -> Thread:
    thread_id = _id(data.get("id"))
    items = read_list(data.get("messages", []))
    selected = items[-MAX_THREAD_MESSAGES:]
    count = data.get("messageCount", len(items))
    if type(count) is not int or count < len(items):
        raise GmailError("invalid_provider_response")
    messages = tuple(_message(read_object(item)) for item in selected)
    if any(message.thread_id not in (None, thread_id) for message in messages) or len(
        {message.id for message in messages}
    ) != len(messages):
        raise GmailError("invalid_provider_response")
    return Thread(thread_id, messages, count > len(selected) or bool(data.get("omittedContent")))


class GoogleGmail:
    def __init__(self, client: httpx2.AsyncClient) -> None:
        self._mcp = WorkspaceMCP(
            client, MCP_URL, frozenset({"search_threads", "get_message", "get_thread"})
        )

    async def search(self, token: AccessToken, query: str) -> Search:
        threads: dict[str, Thread] = {}
        cursor = ""
        seen: set[str] = set()
        partial = False
        for index in range(2):
            try:
                page = await self._mcp.call(
                    token,
                    "search_threads",
                    {"query": query, "pageSize": 4, "pageToken": cursor, "includeTrash": False},
                )
            except GmailError as error:
                if index > 0 and error.code in {
                    "unavailable",
                    "response_too_large",
                    "invalid_provider_response",
                }:
                    return Search(tuple(threads.values()), partial=True)
                raise
            items = read_list(page.get("threads", []))
            if len(items) > 4:
                raise GmailError("invalid_provider_response")
            for item in items:
                thread = _thread(read_object(item))
                threads.setdefault(thread.id, thread)
            next_page = page.get("nextPageToken", "")
            if not isinstance(next_page, str):
                raise GmailError("invalid_provider_response")
            cursor = next_page
            partial |= bool(page.get("omittedContent"))
            if not cursor:
                break
            if len(cursor) > 2048 or cursor in seen:
                raise GmailError("invalid_provider_response")
            seen.add(cursor)
        return Search(tuple(threads.values()), partial or bool(cursor))

    async def message(self, token: AccessToken, message_id: str) -> Message:
        result = await self._mcp.call(
            token, "get_message", {"messageId": _id(message_id), "messageFormat": "FULL_CONTENT"}
        )
        message = _message(result)
        if message.id != message_id:
            raise GmailError("invalid_provider_response")
        return message

    async def thread(self, token: AccessToken, thread_id: str, *, full: bool = True) -> Thread:
        result = await self._mcp.call(
            token,
            "get_thread",
            {"threadId": _id(thread_id), "messageFormat": "FULL_CONTENT" if full else "MINIMAL"},
        )
        thread = _thread(result)
        if thread.id != thread_id:
            raise GmailError("invalid_provider_response")
        return thread
