"""Bounded transport for fixed, allowlisted Workspace MCP reads."""

import asyncio
import json
from collections.abc import Awaitable, Callable
from random import uniform
from re import fullmatch
from typing import cast

import httpx2
from pydantic import SecretStr

MAX_RESPONSE_BYTES = 256 * 1024
type AccessToken = Callable[[SecretStr | None], Awaitable[SecretStr]]


class WorkspaceReadError(Exception):
    def __init__(self, code: str, *, retry_after: int = 0) -> None:
        super().__init__(code)
        self.code = code
        self.retry_after = retry_after


def read_object(value: object) -> dict[str, object]:
    if not isinstance(value, dict):
        raise WorkspaceReadError("invalid_provider_response")
    return cast(dict[str, object], value)


def read_list(value: object) -> list[object]:
    if not isinstance(value, list):
        raise WorkspaceReadError("invalid_provider_response")
    return cast(list[object], value)


def _decode(body: bytes, media_type: str) -> dict[str, object]:
    try:
        if media_type == "text/event-stream":
            # Google's direct read calls return one correlated result, optionally framed as SSE.
            frames = body.decode("utf-8").replace("\r\n", "\n").split("\n\n")
            candidates = [
                read_object(json.loads("\n".join(lines)))
                for frame in frames
                if (
                    lines := [
                        line[5:].lstrip() for line in frame.splitlines() if line.startswith("data:")
                    ]
                )
            ]
            matches = [item for item in candidates if item.get("id") == 1]
            if len(matches) != 1:
                raise WorkspaceReadError("invalid_provider_response")
            envelope = matches[0]
        elif media_type == "application/json":
            envelope = read_object(json.loads(body))
        else:
            raise WorkspaceReadError("invalid_provider_response")
        if (
            envelope.get("jsonrpc") != "2.0"
            or type(envelope.get("id")) is not int
            or envelope["id"] != 1
        ):
            raise WorkspaceReadError("invalid_provider_response")
        if "error" in envelope:
            raise WorkspaceReadError("provider_rejected")
        result = read_object(envelope.get("result"))
        if result.get("isError") is True:
            raise WorkspaceReadError("provider_rejected")
        if "structuredContent" in result:
            return read_object(result["structuredContent"])
        contents = read_list(result.get("content"))
        if len(contents) == 1:
            text = read_object(contents[0])
            if text.get("type") == "text" and isinstance(text.get("text"), str):
                return read_object(json.loads(cast(str, text["text"])))
        raise WorkspaceReadError("invalid_provider_response")
    except (ValueError, RecursionError):
        raise WorkspaceReadError("invalid_provider_response") from None


class WorkspaceMCP:
    def __init__(self, client: httpx2.AsyncClient, url: str, reads: frozenset[str]) -> None:
        self._client = client
        self._url = url
        self._reads = reads

    async def _request(
        self, access: SecretStr, name: str, args: dict[str, object]
    ) -> dict[str, object]:
        if name not in self._reads:
            raise WorkspaceReadError("provider_rejected")
        async with (
            asyncio.timeout(2.5),
            self._client.stream(
                "POST",
                self._url,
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
                raise WorkspaceReadError("reconnect")
            if status == 403:
                raise WorkspaceReadError("forbidden")
            if status == 404:
                raise WorkspaceReadError("not_found")
            if status == 429:
                retry = response.headers.get("retry-after", "")
                delay = min(int(retry), 3600) if fullmatch(r"[0-9]{1,8}", retry) else 30
                raise WorkspaceReadError("rate_limited", retry_after=max(1, delay))
            if status in {500, 502, 503, 504}:
                raise WorkspaceReadError("unavailable")
            if status != 200:
                raise WorkspaceReadError("provider_rejected")
            if response.headers.get("content-encoding", "identity") != "identity":
                raise WorkspaceReadError("invalid_provider_response")
            body = bytearray()
            async for chunk in response.aiter_bytes():
                if len(body) + len(chunk) > MAX_RESPONSE_BYTES:
                    raise WorkspaceReadError("response_too_large")
                body.extend(chunk)
            return _decode(bytes(body), response.headers.get("content-type", "").split(";")[0])

    async def call(
        self, token: AccessToken, name: str, args: dict[str, object]
    ) -> dict[str, object]:
        access = await token(None)
        try:
            return await self._request(access, name, args)
        except WorkspaceReadError as error:
            if error.code == "reconnect":
                access = await token(access)
            elif error.code == "unavailable":
                await asyncio.sleep(uniform(0.15, 0.35))
                access = await token(None)
            else:
                raise
        except (httpx2.TimeoutException, TimeoutError):
            raise WorkspaceReadError("timeout") from None
        except httpx2.RequestError:
            raise WorkspaceReadError("unavailable") from None
        try:
            return await self._request(access, name, args)
        except (httpx2.TimeoutException, TimeoutError):
            raise WorkspaceReadError("timeout") from None
        except httpx2.RequestError:
            raise WorkspaceReadError("unavailable") from None
