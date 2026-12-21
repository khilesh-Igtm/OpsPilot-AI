"""Fixed Workspace write requests. Transport never retries a write."""

from asyncio import timeout
from base64 import urlsafe_b64encode
from datetime import UTC, date, datetime
from email.message import EmailMessage
from email.policy import SMTP
from email.utils import getaddresses
from re import fullmatch
from typing import Protocol
from uuid import UUID

import httpx2
from pydantic import SecretStr

from app.adapters.workspace_mcp import WorkspaceReadError, read_list, read_object
from app.repositories.approvals import ApprovalError
from app.schemas.approvals import (
    Action,
    ApprovedPayload,
    Cancel,
    EventBefore,
    Mail,
    Meeting,
    ReplyBefore,
    address,
)

CALENDAR = "https://www.googleapis.com/calendar/v3"
PRIMARY = CALENDAR + "/calendars/primary/events"
GMAIL = "https://gmail.googleapis.com/gmail/v1/users/me/messages"
REST_CUTOFF = date(2027, 2, 1)
MAX_BODY = 256 * 1024
MESSAGE_ID = r"<[!-;=?-~]+@[!-;=?-~]+>"


class WriteProvider(Protocol):
    async def preview(self, token: SecretStr, action: Action) -> ApprovedPayload: ...
    async def availability(self, token: SecretStr, payload: ApprovedPayload) -> None: ...
    async def dispatch(self, token: SecretStr, id: UUID, payload: ApprovedPayload) -> None: ...
    async def reconcile(self, token: SecretStr, id: UUID, payload: ApprovedPayload) -> bool: ...


def rest_available() -> bool:
    return datetime.now(UTC).date() < REST_CUTOFF


def _stamp(value: object) -> datetime:
    if not isinstance(value, str) or len(value) > 48:
        raise ValueError
    stamp = datetime.fromisoformat(value)
    if stamp.utcoffset() is None:
        raise ValueError
    return stamp


def _text(value: object, limit: int) -> str:
    if not isinstance(value, str) or len(value) > limit:
        raise ValueError
    return value


def _event_before(data: dict[str, object]) -> EventBefore:
    if (
        read_object(data.get("organizer")).get("self") is not True
        or data.get("status") == "cancelled"
        or data.get("eventType", "default") != "default"
        or data.get("recurrence")
        or data.get("recurringEventId")
        or data.get("attendeesOmitted")
    ):
        raise ApprovalError("unsupported_event")
    start, end = read_object(data.get("start")), read_object(data.get("end"))
    etag = _text(data.get("etag"), 160)
    if not fullmatch(r'"[!#-~]+"', etag):
        raise ValueError
    return EventBefore(
        etag=etag,
        title=_text(data.get("summary", ""), 160),
        description=_text(data.get("description", ""), 2000),
        start=_stamp(start.get("dateTime")),
        end=_stamp(end.get("dateTime")),
        zone=_text(start.get("timeZone", "UTC"), 64),
        attendees=[
            address(_text(read_object(item).get("email"), 254))
            for item in read_list(data.get("attendees", []))
        ],
    )


def _headers(data: dict[str, object]) -> dict[str, str]:
    values: dict[str, str] = {}
    for header in read_list(read_object(data.get("payload")).get("headers")):
        item = read_object(header)
        name = _text(item.get("name"), 128).casefold()
        if name in ("from", "reply-to", "subject", "message-id", "references"):
            if name in values:
                raise ValueError
            value = _text(item.get("value"), 1000)
            if "\r" in value or "\n" in value or "\x00" in value:
                raise ValueError
            values[name] = value
    return values


def _mail_id(id: UUID) -> str:
    return f"<{id.hex}@opspilot.invalid>"


class GoogleApprovalProvider:
    def __init__(self, client: httpx2.AsyncClient) -> None:
        self._client = client

    async def _http(
        self,
        token: SecretStr,
        method: str,
        url: str,
        *,
        query: dict[str, str] | None = None,
        payload: dict[str, object] | None = None,
        etag: str | None = None,
        write: bool = False,
    ) -> dict[str, object]:
        if not rest_available():
            raise ApprovalError("transport_disabled")
        headers = {
            "Authorization": "Bearer " + token.get_secret_value(),
            "Accept-Encoding": "identity",
        }
        if etag:
            headers["If-Match"] = etag
        try:
            async with (
                timeout(3),
                self._client.stream(
                    method,
                    url,
                    headers=headers,
                    params=query,
                    json=payload,
                    follow_redirects=False,
                ) as response,
            ):
                status = response.status_code
                if status in (404, 410):
                    raise ApprovalError("not_found")
                if status in (409, 412):
                    raise ApprovalError("event_changed" if status == 412 else "uncertain")
                if status in (400, 401, 403, 429):
                    raise ApprovalError(
                        {
                            400: "provider_rejected",
                            401: "reconnect",
                            403: "forbidden",
                            429: "rate_limited",
                        }[status]
                    )
                if status == 204:
                    return {}
                if (
                    status not in (200, 201)
                    or response.headers.get("content-encoding", "identity") != "identity"
                ):
                    raise ApprovalError("uncertain" if write else "unavailable")
                body = bytearray()
                async for chunk in response.aiter_bytes():
                    if len(body) + len(chunk) > MAX_BODY:
                        raise ApprovalError("uncertain" if write else "unavailable")
                    body.extend(chunk)
                # Decode only a bounded object; discard the provider's response text.
                return read_object(httpx2.Response(200, content=bytes(body)).json())
        except ApprovalError:
            raise
        except (httpx2.RequestError, TimeoutError, ValueError, WorkspaceReadError, RecursionError):
            raise ApprovalError("uncertain" if write else "unavailable") from None

    async def preview(self, token: SecretStr, action: Action) -> ApprovedPayload:
        try:
            if isinstance(action, Mail) and action.target is not None:
                return await self._reply_preview(token, action, action.target)
            if isinstance(action, (Meeting, Cancel)) and action.target is not None:
                data = await self._http(token, "GET", f"{PRIMARY}/{action.target}")
                if data.get("id") != action.target:
                    raise ValueError
                before = _event_before(data)
                if before.attendees and action.notifications != "all":
                    raise ApprovalError("notifications_required")
                return ApprovedPayload(action=action, event=before)
            return ApprovedPayload(action=action)
        except (ValueError, KeyError):
            raise ApprovalError("unsupported_target") from None

    async def _reply_preview(self, token: SecretStr, action: Mail, target: str) -> ApprovedPayload:
        data = await self._http(token, "GET", f"{GMAIL}/{target}", query={"format": "metadata"})
        headers = _headers(data)
        senders = getaddresses([headers.get("reply-to", headers.get("from", ""))], strict=True)
        if len(senders) != 1:
            raise ValueError
        sender = address(senders[0][1])
        original_subject = headers.get("subject", "")
        expected = (
            original_subject
            if original_subject.lower().startswith("re: ")
            else f"Re: {original_subject}"
        )
        message = headers.get("message-id", "")
        parts = headers.get("references", "").split()
        labels = read_list(data.get("labelIds", []))
        if (
            data.get("id") != target
            or any(label in labels for label in ("DRAFT", "SENT", "SPAM", "TRASH"))
            or sender.casefold() != action.to[0].casefold()
            or expected != action.subject
            or not fullmatch(MESSAGE_ID, message)
            or any(not fullmatch(MESSAGE_ID, part) for part in parts)
        ):
            raise ApprovalError("reply_changed")
        return ApprovedPayload(
            action=action,
            reply=ReplyBefore(
                thread=_text(data.get("threadId"), 160),
                message_header=message,
                references=" ".join([*parts, message]),
            ),
        )

    async def availability(self, token: SecretStr, payload: ApprovedPayload) -> None:
        action, old = payload.action, payload.event
        if not isinstance(action, Meeting):
            return
        if action.start <= datetime.now(UTC):
            raise ApprovalError("event_time_passed")
        if old is not None:
            if (old.start, old.end) == (action.start, action.end):
                return
            if old.start < action.end and action.start < old.end:
                raise ApprovalError("availability_conflict")
        data = await self._http(
            token,
            "POST",
            CALENDAR + "/freeBusy",
            payload={
                "timeMin": action.start.isoformat(),
                "timeMax": action.end.isoformat(),
                "items": [{"id": "primary"}],
            },
        )
        calendars = read_object(data.get("calendars"))
        if len(calendars) != 1 or not ({"primary", payload.account_email} & set(calendars)):
            raise ApprovalError("availability_unknown")
        calendar = read_object(next(iter(calendars.values())))
        if calendar.get("errors") or "busy" not in calendar:
            raise ApprovalError("availability_unknown")
        if read_list(calendar["busy"]):
            raise ApprovalError("availability_conflict")

    async def dispatch(self, token: SecretStr, id: UUID, payload: ApprovedPayload) -> None:
        action, old = payload.action, payload.event
        if isinstance(action, Mail):
            mail = EmailMessage(policy=SMTP)
            if payload.account_email is None:
                raise ApprovalError("invalid_payload")
            mail["From"] = address(payload.account_email)
            mail["To"], mail["Subject"], mail["Message-ID"] = (
                ", ".join(action.to),
                action.subject,
                _mail_id(id),
            )
            body: dict[str, object] = {}
            if payload.reply is not None:
                mail["In-Reply-To"] = payload.reply.message_header
                mail["References"] = payload.reply.references
                body["threadId"] = payload.reply.thread
            mail.set_content(action.body)
            body["raw"] = urlsafe_b64encode(mail.as_bytes()).decode("ascii").rstrip("=")
            result = await self._http(token, "POST", GMAIL + "/send", payload=body, write=True)
            if not isinstance(result.get("id"), str) or not result["id"]:
                raise ApprovalError("uncertain")
            return
        query: dict[str, str] = {"sendUpdates": action.notifications}
        if isinstance(action, Cancel) and old is not None:
            await self._http(
                token,
                "DELETE",
                f"{PRIMARY}/{action.target}",
                query=query,
                etag=old.etag,
                write=True,
            )
            return
        if not isinstance(action, Meeting):
            raise ApprovalError("invalid_payload")
        change: dict[str, object] = {
            "summary": action.title,
            "description": action.description,
            "start": {"dateTime": action.start.isoformat(), "timeZone": action.zone},
            "end": {"dateTime": action.end.isoformat(), "timeZone": action.zone},
            "extendedProperties": {"private": {"opspilotOperation": id.hex}},
        }
        if old is None:
            change.update(id=id.hex, attendees=[{"email": email} for email in action.attendees])
            result = await self._http(
                token, "POST", PRIMARY, query=query, payload=change, write=True
            )
        else:
            result = await self._http(
                token,
                "PATCH",
                f"{PRIMARY}/{action.target}",
                query=query,
                etag=old.etag,
                payload=change,
                write=True,
            )
        if result.get("id") != (action.target or id.hex):
            raise ApprovalError("uncertain")

    async def reconcile(self, token: SecretStr, id: UUID, payload: ApprovedPayload) -> bool:
        action = payload.action
        if isinstance(action, Cancel):
            # Absence cannot attribute a cancellation to this request.
            return False
        if isinstance(action, Mail):
            listing = await self._http(
                token,
                "GET",
                GMAIL,
                query={
                    "q": f"in:sent rfc822msgid:{_mail_id(id)}",
                    "maxResults": "2",
                },
            )
            matches = read_list(listing.get("messages", []))
            if len(matches) != 1 or listing.get("nextPageToken"):
                return False
            target = read_object(matches[0]).get("id")
            if not isinstance(target, str) or not fullmatch(r"[A-Za-z0-9_-]{1,160}", target):
                return False
            result = await self._http(
                token, "GET", f"{GMAIL}/{target}", query={"format": "metadata"}
            )
            return (
                result.get("id") == target
                and "SENT" in read_list(result.get("labelIds", []))
                and _headers(result).get("message-id") == _mail_id(id)
            )
        try:
            result = await self._http(token, "GET", f"{PRIMARY}/{action.target or id.hex}")
        except ApprovalError as error:
            if error.code == "not_found":
                return False
            raise
        return (
            read_object(read_object(result.get("extendedProperties", {})).get("private", {})).get(
                "opspilotOperation"
            )
            == id.hex
        )
