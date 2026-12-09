"""Fixed, read-only Google Gmail MCP transport."""

import asyncio
import json
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from random import uniform
from re import fullmatch
from typing import Literal, Protocol, cast

import httpx2
from pydantic import SecretStr

from app.adapters.gmail_content import excerpt, html_excerpt, mime_excerpt

MCP_URL = "https://gmailmcp.googleapis.com/mcp/v1self"
MAX_RESPONSE_BYTES = 256 * 1024
MAX_THREAD_MESSAGES = 20
type ReadTool = Literal["search_threads", "get_message", "get_thread"]
type AccessToken = Callable[[SecretStr | None], Awaitable[SecretStr]]


class GmailError(Exception):
    def __init__(self, code: str, *, retry_after: int = 0) -> None:
        super().__init__(code)
        self.code = code
        self.retry_after = retry_after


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


def _object(value: object) -> dict[str, object]:
    if not isinstance(value, dict):
        raise GmailError("invalid_provider_response")
    return cast(dict[str, object], value)


def _list(value: object) -> list[object]:
    if not isinstance(value, list):
        raise GmailError("invalid_provider_response")
    return cast(list[object], value)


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
    recipients = _list(data.get("toRecipients", []))
    recipient = _string(recipients[0]) if len(recipients) == 1 else ""
    recipients_count = len(recipients) + sum(
        len(_list(data.get(key, []))) for key in ("ccRecipients", "bccRecipients")
    )
    labels = frozenset(_string(label) for label in _list(data.get("labelIds", [])))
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
    items = _list(data.get("messages", []))
    selected = items[-MAX_THREAD_MESSAGES:]
    count = data.get("messageCount", len(items))
    if type(count) is not int or count < len(items):
        raise GmailError("invalid_provider_response")
    messages = tuple(_message(_object(item)) for item in selected)
    if any(message.thread_id not in (None, thread_id) for message in messages) or len(
        {message.id for message in messages}
    ) != len(messages):
        raise GmailError("invalid_provider_response")
    return Thread(thread_id, messages, count > len(selected) or bool(data.get("omittedContent")))


def _decode(body: bytes, media_type: str) -> dict[str, object]:
    try:
        if media_type == "text/event-stream":
            # Google's direct read calls return one correlated result, optionally framed as SSE.
            frames = body.decode("utf-8").replace("\r\n", "\n").split("\n\n")
            candidates = [
                _object(json.loads("\n".join(lines)))
                for frame in frames
                if (
                    lines := [
                        line[5:].lstrip() for line in frame.splitlines() if line.startswith("data:")
                    ]
                )
            ]
            matches = [item for item in candidates if item.get("id") == 1]
            if len(matches) != 1:
                raise GmailError("invalid_provider_response")
            envelope = matches[0]
        elif media_type == "application/json":
            envelope = _object(json.loads(body))
        else:
            raise GmailError("invalid_provider_response")
        if (
            envelope.get("jsonrpc") != "2.0"
            or type(envelope.get("id")) is not int
            or envelope["id"] != 1
        ):
            raise GmailError("invalid_provider_response")
        if "error" in envelope:
            raise GmailError("provider_rejected")
        result = _object(envelope.get("result"))
        if result.get("isError") is True:
            raise GmailError("provider_rejected")
        if "structuredContent" in result:
            return _object(result["structuredContent"])
        contents = _list(result.get("content"))
        if len(contents) == 1:
            text = _object(contents[0])
            if text.get("type") == "text" and isinstance(text.get("text"), str):
                return _object(json.loads(_string(text["text"])))
        raise GmailError("invalid_provider_response")
    except (ValueError, RecursionError):
        raise GmailError("invalid_provider_response") from None


class GoogleGmail:
    def __init__(self, client: httpx2.AsyncClient) -> None:
        self._client = client

    async def _request(
        self, access: SecretStr, name: ReadTool, args: dict[str, str | int | bool]
    ) -> dict[str, object]:
        if name not in {"search_threads", "get_message", "get_thread"}:
            raise GmailError("provider_rejected")
        async with (
            asyncio.timeout(2.5),
            self._client.stream(
                "POST",
                MCP_URL,
                follow_redirects=False,
                headers={
                    "Authorization": "Bearer " + access.get_secret_value(),
                    "Accept": "application/json, text/event-stream",
                    "Accept-Encoding": "identity",
                },
                json={
                    "jsonrpc": "2.0",
                    "id": 1,
                    "method": "tools/call",
                    "params": {"name": name, "arguments": args},
                },
            ) as response,
        ):
            status = response.status_code
            if status == 401:
                raise GmailError("reconnect")
            if status == 403:
                raise GmailError("forbidden")
            if status == 404:
                raise GmailError("not_found")
            if status == 429:
                retry = response.headers.get("retry-after", "")
                delay = min(int(retry), 3600) if fullmatch(r"[0-9]{1,8}", retry) else 30
                raise GmailError("rate_limited", retry_after=max(1, delay))
            if status in {500, 502, 503, 504}:
                raise GmailError("unavailable")
            if status != 200:
                raise GmailError("provider_rejected")
            if response.headers.get("content-encoding", "identity") != "identity":
                raise GmailError("invalid_provider_response")
            body = bytearray()
            async for chunk in response.aiter_bytes():
                if len(body) + len(chunk) > MAX_RESPONSE_BYTES:
                    raise GmailError("response_too_large")
                body.extend(chunk)
            return _decode(bytes(body), response.headers.get("content-type", "").split(";")[0])

    async def _call(
        self, token: AccessToken, name: ReadTool, args: dict[str, str | int | bool]
    ) -> dict[str, object]:
        access = await token(None)
        try:
            return await self._request(access, name, args)
        except GmailError as error:
            if error.code == "reconnect":
                access = await token(access)
            elif error.code == "unavailable":
                await asyncio.sleep(uniform(0.15, 0.35))
                access = await token(None)
            else:
                raise
        except (httpx2.TimeoutException, TimeoutError):
            raise GmailError("timeout") from None
        except httpx2.RequestError:
            raise GmailError("unavailable") from None
        try:
            return await self._request(access, name, args)
        except (httpx2.TimeoutException, TimeoutError):
            raise GmailError("timeout") from None
        except httpx2.RequestError:
            raise GmailError("unavailable") from None

    async def search(self, token: AccessToken, query: str) -> Search:
        threads: dict[str, Thread] = {}
        cursor = ""
        seen: set[str] = set()
        partial = False
        for index in range(2):
            try:
                page = await self._call(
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
            items = _list(page.get("threads", []))
            if len(items) > 4:
                raise GmailError("invalid_provider_response")
            for item in items:
                thread = _thread(_object(item))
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
        result = await self._call(
            token, "get_message", {"messageId": _id(message_id), "messageFormat": "FULL_CONTENT"}
        )
        message = _message(result)
        if message.id != message_id:
            raise GmailError("invalid_provider_response")
        return message

    async def thread(self, token: AccessToken, thread_id: str, *, full: bool = True) -> Thread:
        result = await self._call(
            token,
            "get_thread",
            {"threadId": _id(thread_id), "messageFormat": "FULL_CONTENT" if full else "MINIMAL"},
        )
        thread = _thread(result)
        if thread.id != thread_id:
            raise GmailError("invalid_provider_response")
        return thread
