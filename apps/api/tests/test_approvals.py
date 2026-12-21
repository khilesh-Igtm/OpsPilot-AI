import json
from base64 import urlsafe_b64decode
from email import policy
from email.parser import BytesParser
from uuid import UUID

import httpx2
import pytest
from pydantic import SecretStr, ValidationError

from app.adapters.approval_google import GoogleApprovalProvider
from app.adapters.checkpoint import CheckpointCipher
from app.repositories.approvals import ApprovalError
from app.repositories.runs import RunError
from app.schemas.approvals import (
    ApprovalDecision,
    ApprovedPayload,
    Cancel,
    Mail,
    Meeting,
    NewApprovals,
)
from app.services.approval_graph import ApprovalGraph

pytestmark = pytest.mark.anyio
ID = UUID("cd38642a-5d28-4a33-acab-0a0e834ebfc8")
TOKEN = SecretStr("synthetic-token")


async def test_restart_interrupt_and_authenticated_context() -> None:
    cipher = CheckpointCipher(b"F" * 32)
    checkpoint = await ApprovalGraph(cipher).suspend("approved-version", b"owner-and-version")
    assert b"approved-version" not in checkpoint
    assert await ApprovalGraph(cipher).resume("approved-version", b"owner-and-version", checkpoint)
    with pytest.raises(RunError):
        await ApprovalGraph(cipher).resume("approved-version", b"changed-version", checkpoint)
    with pytest.raises(RunError):
        await ApprovalGraph(cipher).resume(
            "approved-version", b"owner-and-version", checkpoint[:-1] + bytes([checkpoint[-1] ^ 1])
        )


def test_exact_schema_rejects_untrusted_instructions_as_fields() -> None:
    with pytest.raises(ValidationError):
        Mail(
            kind="gmail_send",
            to=["test@example.test\r\nBcc: other@example.test"],
            subject="S",
            body="B",
        )
    with pytest.raises(ValidationError):
        ApprovalDecision(decision="approve", version=1, digest="a" * 64)
    with pytest.raises(ValidationError):
        NewApprovals.model_validate(
            {
                "actions": [
                    {
                        "kind": "gmail_send",
                        "to": ["test@example.test"],
                        "subject": "S",
                        "body": "B",
                        "owner_id": str(ID),
                        "tool": "send_message",
                    }
                ]
            }
        )


async def test_gmail_single_dispatch_and_positive_read_only_reconciliation(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr("app.adapters.approval_google.rest_available", lambda: True)
    observed: list[tuple[str, str]] = []
    expected = f"<{ID.hex}@opspilot.invalid>"

    def serve(request: httpx2.Request) -> httpx2.Response:
        observed.append((request.method, request.url.path))
        if request.url.path.endswith("/send"):
            encoded = json.loads(request.content)["raw"]
            sent = BytesParser(policy=policy.default).parsebytes(
                urlsafe_b64decode(encoded + "=" * (-len(encoded) % 4))
            )
            assert sent["Message-ID"] == expected and sent["To"] == "test@example.test"
            assert sent["Subject"] == "Approved subject"
            assert sent.get_content_type() == "text/plain"
            assert sent.get_payload(decode=True) == b"Synthetic approved content\r\n"
            return httpx2.Response(503, text="private provider details")
        if request.url.path.endswith("/messages"):
            assert request.url.params["q"] == f"in:sent rfc822msgid:{expected}"
            return httpx2.Response(200, json={"messages": [{"id": "sent-id"}]})
        return httpx2.Response(
            200,
            json={
                "id": "sent-id",
                "labelIds": ["SENT"],
                "payload": {"headers": [{"name": "Message-ID", "value": expected}]},
            },
        )

    action = Mail(
        kind="gmail_send",
        to=["test@example.test"],
        subject="Approved subject",
        body="Synthetic approved content",
    )
    async with httpx2.AsyncClient(transport=httpx2.MockTransport(serve)) as client:
        provider = GoogleApprovalProvider(client)
        payload = (await provider.preview(TOKEN, action)).model_copy(
            update={"account_email": "owner@example.test"}
        )
        with pytest.raises(ApprovalError, match="^uncertain$"):
            await provider.dispatch(TOKEN, ID, payload)
        assert await provider.reconcile(TOKEN, ID, payload)
    assert [method for method, _ in observed] == ["POST", "GET", "GET"]


async def test_calendar_primary_owned_precondition_and_no_retry(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr("app.adapters.approval_google.rest_available", lambda: True)
    methods = []

    def serve(request: httpx2.Request) -> httpx2.Response:
        methods.append(request.method)
        assert request.url.path.endswith("/calendars/primary/events/event-one")
        if request.method == "GET":
            return httpx2.Response(
                200,
                json={
                    "id": "event-one",
                    "organizer": {"self": True},
                    "etag": '"version-one"',
                    "start": {"dateTime": "2090-01-01T10:00:00Z"},
                    "end": {"dateTime": "2090-01-01T11:00:00Z"},
                },
            )
        assert request.headers["If-Match"] == '"version-one"'
        assert request.url.params["sendUpdates"] == "all"
        assert (
            json.loads(request.content)["extendedProperties"]["private"]["opspilotOperation"]
            == ID.hex
        )
        return httpx2.Response(412)

    meeting = Meeting.model_validate_json(
        json.dumps(
            {
                "kind": "calendar_update",
                "title": "Approved update",
                "target": "event-one",
                "start": "2090-01-01T12:00:00Z",
                "end": "2090-01-01T13:00:00Z",
                "zone": "UTC",
                "notifications": "all",
            }
        )
    )
    async with httpx2.AsyncClient(transport=httpx2.MockTransport(serve)) as client:
        provider = GoogleApprovalProvider(client)
        payload = await provider.preview(TOKEN, meeting)
        with pytest.raises(ApprovalError, match="^event_changed$"):
            await provider.dispatch(TOKEN, ID, payload)
    assert methods == ["GET", "PATCH"]


async def test_policy_gate_blocks_transport_without_network(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr("app.adapters.approval_google.rest_available", lambda: False)

    def serve(_: httpx2.Request) -> httpx2.Response:
        pytest.fail("The transport gate must run before the request")

    async with httpx2.AsyncClient(transport=httpx2.MockTransport(serve)) as client:
        with pytest.raises(ApprovalError, match="^transport_disabled$"):
            await GoogleApprovalProvider(client).dispatch(
                TOKEN,
                ID,
                ApprovedPayload(
                    account_email="owner@example.test",
                    action=Mail(kind="gmail_send", to=["test@example.test"], subject="S", body="B"),
                ),
            )


async def test_reply_threads_and_calendar_cancel_confirmation(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr("app.adapters.approval_google.rest_available", lambda: True)
    operations = []

    def serve(request: httpx2.Request) -> httpx2.Response:
        path = request.url.path
        operations.append(request.method)
        if path.endswith("/source-message"):
            return httpx2.Response(
                200,
                json={
                    "id": "source-message",
                    "threadId": "source-thread",
                    "labelIds": ["INBOX"],
                    "payload": {
                        "headers": [
                            {"name": "From", "value": "Test recipient <test@example.test>"},
                            {"name": "Subject", "value": "Original"},
                            {"name": "Message-ID", "value": "<source@example.test>"},
                        ]
                    },
                },
            )
        if path.endswith("/send"):
            data = json.loads(request.content)
            assert data["threadId"] == "source-thread"
            raw = data["raw"]
            sent = BytesParser(policy=policy.default).parsebytes(
                urlsafe_b64decode(raw + "=" * (-len(raw) % 4))
            )
            assert str(sent["In-Reply-To"]) == "<source@example.test>"
            return httpx2.Response(200, json={"id": "sent-reply"})
        if request.method == "GET":
            return httpx2.Response(
                200,
                json={
                    "id": "event-one",
                    "organizer": {"self": True},
                    "etag": '"version-one"',
                    "start": {"dateTime": "2090-01-01T10:00:00Z"},
                    "end": {"dateTime": "2090-01-01T11:00:00Z"},
                    "attendees": [{"email": "test@example.test"}],
                },
            )
        assert request.method == "DELETE" and request.headers["If-Match"] == '"version-one"'
        assert request.url.params["sendUpdates"] == "all"
        return httpx2.Response(204)

    async with httpx2.AsyncClient(transport=httpx2.MockTransport(serve)) as client:
        provider = GoogleApprovalProvider(client)
        source = Mail(
            kind="gmail_reply",
            target="source-message",
            to=["test@example.test"],
            subject="Re: Original",
            body="Approved reply",
        )
        preview = (await provider.preview(TOKEN, source)).model_copy(
            update={"account_email": "owner@example.test"}
        )
        await provider.dispatch(TOKEN, ID, preview)
        cancel = Cancel(kind="calendar_cancel", target="event-one", notifications="all")
        await provider.dispatch(TOKEN, ID, await provider.preview(TOKEN, cancel))
        assert not await provider.reconcile(TOKEN, ID, await provider.preview(TOKEN, cancel))
    assert operations == ["GET", "POST", "GET", "DELETE", "GET"]
