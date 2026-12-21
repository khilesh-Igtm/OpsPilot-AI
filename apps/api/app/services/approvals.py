"""Durable approval ledger and sole provider-write entry point."""

from dataclasses import dataclass
from datetime import timedelta
from hashlib import sha256
from hmac import compare_digest
from typing import Literal, Protocol, cast
from uuid import UUID, uuid4

from pydantic import SecretStr
from sqlalchemy import func, select
from sqlalchemy.exc import SQLAlchemyError

from app.adapters.approval_google import WriteProvider, rest_available
from app.adapters.checkpoint import CheckpointCipher
from app.adapters.google_workspace import Capability, WorkspaceError
from app.adapters.workspace_mcp import WorkspaceReadError
from app.db.ownership import OwnerScope
from app.models import Approval, LoginSession, WorkspaceGrant
from app.repositories.approvals import (
    CLAIM_TTL,
    REVIEW_TTL,
    ApprovalError,
    ApprovalRepository,
    decision_event,
    settle,
    terminate,
)
from app.repositories.runs import RunError
from app.schemas.approvals import (
    Action,
    ApprovalDecision,
    ApprovalPreview,
    ApprovalView,
    ApprovedPayload,
    Kind,
    Mail,
    Meeting,
    address,
)
from app.services.approval_graph import ApprovalGraph
from app.services.llm import RequestAdmission

type Mode = Literal["live", "demo"]


class WorkspaceAccess(Protocol):
    async def access_token(self, scope: OwnerScope, capability: Capability) -> SecretStr: ...


@dataclass(frozen=True, slots=True)
class DispatchSession:
    id: UUID
    idle_seconds: int


def live_allowed(owner: str, configured_owner: str, recipient: str) -> bool:
    try:
        return (
            rest_available()
            and address(owner).casefold() == address(configured_owner).casefold()
            and bool(address(recipient))
        )
    except ValueError:
        return False


def _scope(kind: str) -> Capability:
    return "gmail_send" if kind.startswith("gmail_") else "calendar_write"


def _bound(row: Approval, version: int) -> bytes:
    return (
        b"workspace-approval:v1:"
        + row.owner_id.bytes
        + row.run_id.bytes
        + row.id.bytes
        + f":{row.mode}:{row.kind}:{row.grant_version}:{version}".encode("ascii")
    )


def _same_grant(row: Approval, grant: WorkspaceGrant | None) -> bool:
    if row.mode == "demo":
        return True
    return (
        grant is not None
        and grant.status == "connected"
        and grant.version == row.grant_version
        and getattr(grant, _scope(row.kind)) is True
    )


def _binding(row: Approval) -> str:
    return f"{row.id}:{row.version}:{row.digest}"


class ApprovalService:
    def __init__(
        self,
        repository: ApprovalRepository,
        cipher: CheckpointCipher,
        workspace: WorkspaceAccess | None,
        provider: WriteProvider,
        *,
        demo: bool,
        live_email: str,
        live_recipient: str,
    ) -> None:
        self._repo, self._cipher, self._workspace, self._provider = (
            repository,
            cipher,
            workspace,
            provider,
        )
        self._graph = ApprovalGraph(cipher)
        self._mode: Mode = "demo" if demo else "live"
        self._live_email, self._recipient = live_email, live_recipient
        self._admission = RequestAdmission(
            timeout_seconds=12, concurrency=3, user_requests_per_minute=10, requests_per_minute=40
        )

    def available(self, email: str) -> bool:
        return self._mode == "demo" or (
            self._workspace is not None and live_allowed(email, self._live_email, self._recipient)
        )

    def _check_mode(self, email: str, row: Approval | None = None) -> None:
        if not self.available(email) or (row is not None and row.mode != self._mode):
            raise ApprovalError("approvals_disabled")

    def _open(self, row: Approval) -> ApprovedPayload:
        try:
            context = _bound(row, row.version)
            if row.payload is None:
                raise ValueError
            value = self._cipher.open(row.payload, context)
            if not isinstance(value, str) or not compare_digest(
                sha256(context + value.encode("utf-8")).hexdigest(), row.digest
            ):
                raise ValueError
            payload = ApprovedPayload.model_validate_json(value)
            if payload.action.kind != row.kind:
                raise ValueError
            return payload
        except (ValueError, TypeError, RunError):
            raise ApprovalError("invalid_payload") from None

    async def _seal(
        self, row: Approval, payload: ApprovedPayload, version: int
    ) -> tuple[str, bytes, bytes]:
        canonical = payload.model_dump_json()
        context = _bound(row, version)
        digest = sha256(context + canonical.encode("utf-8")).hexdigest()
        checkpoint = await self._graph.suspend(f"{row.id}:{version}:{digest}", context)
        return digest, self._cipher.seal(canonical, context), checkpoint

    def _view(self, row: Approval) -> ApprovalView:
        payload = self._open(row) if row.payload is not None and row.mode == self._mode else None
        return ApprovalView(
            id=row.id,
            run_id=row.run_id,
            kind=cast(Kind, row.kind),
            version=row.version,
            digest=row.digest,
            status=row.status,
            mode=row.mode,
            expires_at=row.expires_at,
            updated_at=row.updated_at,
            reason=row.reason,
            payload=ApprovalPreview(
                action=payload.action,
                event=payload.event,
                thread=payload.reply.thread if payload.reply else None,
            )
            if payload
            else None,
        )

    async def list_owned(self, scope: OwnerScope, email: str) -> list[ApprovalView]:
        self._check_mode(email)
        return [self._view(row) for row in await self._repo.list(scope, live=self._mode == "live")]

    async def _token(self, scope: OwnerScope, capability: Capability) -> SecretStr:
        if self._workspace is None:
            raise ApprovalError("approvals_disabled")
        return await self._workspace.access_token(scope, capability)

    async def _preview(self, scope: OwnerScope, action: Action, email: str) -> ApprovedPayload:
        if self._mode == "demo":
            return ApprovedPayload(action=action, account_email=email)
        capability = _scope(action.kind)
        await self._token(scope, capability)
        if isinstance(action, Mail):
            token = await self._token(scope, "gmail_readonly" if action.target else capability)
        else:
            token = await self._token(scope, capability)
        payload = await self._provider.preview(token, action)
        if isinstance(action, Mail):
            recipients = action.to
        elif isinstance(action, Meeting) and payload.event is None:
            recipients = action.attendees
        else:
            recipients = payload.event.attendees if payload.event else []
        allowed = {self._recipient.casefold()}
        if not isinstance(action, Mail):
            allowed.add(email.casefold())
        if any(recipient.casefold() not in allowed for recipient in recipients):
            raise ApprovalError("test_recipient_required")
        return payload.model_copy(update={"account_email": email})

    async def create(
        self, scope: OwnerScope, email: str, actions: list[Action]
    ) -> list[ApprovalView]:
        self._check_mode(email)
        async with self._admission.admission(scope.user_id):
            async with self._repo.transaction(scope, lock_grant=self._mode == "live") as (
                _,
                grant,
                now,
            ):
                if self._mode == "live" and (grant is None or grant.status != "connected"):
                    raise ApprovalError("reconnect")
                grant_version = grant.version if grant is not None else 0
            run = uuid4()
            rows = []
            for action in actions:
                row = Approval(
                    id=uuid4(),
                    owner_id=scope.user_id,
                    run_id=run,
                    kind=action.kind,
                    service=action.kind.split("_")[0],
                    mode=self._mode,
                    status="pending",
                    version=1,
                    grant_version=grant_version,
                    created_at=now,
                    updated_at=now,
                    expires_at=now + REVIEW_TTL,
                )
                payload = await self._preview(scope, action, email)
                row.digest, row.payload, row.checkpoint = await self._seal(
                    row, payload, row.version
                )
                rows.append(row)
            async with self._repo.transaction(
                scope, lock_grant=self._mode == "live", lock_owner=True
            ) as (session, grant, now):
                if any(not _same_grant(row, grant) for row in rows):
                    raise ApprovalError("grant_changed")
                outstanding = await session.scalar(
                    select(func.count())
                    .select_from(Approval)
                    .where(
                        scope.owns(Approval.owner_id),
                        Approval.expires_at > now,
                        Approval.status.in_(("pending", "checking", "dispatching", "uncertain")),
                    )
                )
                if (outstanding or 0) + len(rows) > 20:
                    raise ApprovalError("too_many_approvals")
                for row in rows:
                    session.add(row)
                await session.flush()
                for row in rows:
                    decision_event(session, row, "submitted", now)
            return [self._view(row) for row in rows]

    def _validate(
        self, row: Approval, grant: WorkspaceGrant | None, email: str, decision: ApprovalDecision
    ) -> None:
        self._check_mode(email, row)
        if row.version != decision.version or not compare_digest(row.digest, decision.digest):
            raise ApprovalError("approval_changed")
        if not _same_grant(row, grant):
            raise ApprovalError("grant_changed")

    async def decide(
        self,
        scope: OwnerScope,
        email: str,
        id: UUID,
        decision: ApprovalDecision,
        *,
        session: DispatchSession | None = None,
    ) -> ApprovalView:
        self._check_mode(email)
        if decision.decision == "reject":
            async with self._repo.transaction(scope, lock_grant=self._mode == "live") as (
                db,
                g,
                now,
            ):
                row = await self._repo.owned(db, scope, id)
                self._validate(row, g, email, decision)
                settle(db, row, now)
                if row.status in ("pending", "checking"):
                    terminate(db, row, "rejected", now)
                return self._view(row)
        async with self._admission.admission(scope.user_id):
            if decision.decision == "edit":
                return await self._edit(scope, email, id, decision)
            if decision.decision == "reconcile":
                return await self._reconcile(scope, email, id, decision)
            return await self._approve(scope, email, id, decision, session)

    async def _edit(
        self, scope: OwnerScope, email: str, id: UUID, decision: ApprovalDecision
    ) -> ApprovalView:
        action = decision.action
        assert action is not None
        async with self._repo.transaction(scope, lock_grant=self._mode == "live") as (
            db,
            grant,
            now,
        ):
            old = await self._repo.owned(db, scope, id)
            self._validate(old, grant, email, decision)
            settle(db, old, now)
            if old.status != "pending":
                return self._view(old)
            if action.kind != old.kind or old.version >= 100:
                raise ApprovalError("invalid_edit")
        version = old.version + 1
        sealed = await self._seal(old, await self._preview(scope, action, email), version)
        async with self._repo.transaction(scope, lock_grant=self._mode == "live") as (
            db,
            grant,
            now,
        ):
            row = await self._repo.owned(db, scope, id)
            self._validate(row, grant, email, decision)
            settle(db, row, now)
            if row.status == "pending":
                row.version = version
                row.digest, row.payload, row.checkpoint = sealed
                decision_event(db, row, "edited", now)
            return self._view(row)

    async def _approve(
        self,
        scope: OwnerScope,
        email: str,
        id: UUID,
        decision: ApprovalDecision,
        session: DispatchSession | None,
    ) -> ApprovalView:
        claim = uuid4()
        async with self._repo.transaction(scope, lock_grant=self._mode == "live") as (
            db,
            grant,
            now,
        ):
            row = await self._repo.owned(db, scope, id)
            self._validate(row, grant, email, decision)
            settle(db, row, now)
            if row.status != "pending":
                return self._view(row)
            row.status, row.claim, row.lease_until = "checking", claim, now + CLAIM_TTL
            decision_event(db, row, "approved", now)
        try:
            payload = self._open(row)
            if row.checkpoint is None or not await self._graph.resume(
                _binding(row), _bound(row, row.version), row.checkpoint
            ):
                raise ApprovalError("invalid_payload")
            token = None
            if self._mode == "live":
                if await self._preview(scope, payload.action, email) != payload:
                    raise ApprovalError("proposal_changed")
                if isinstance(payload.action, Meeting):
                    await self._provider.availability(await self._token(scope, "calendar"), payload)
                token = await self._token(scope, _scope(row.kind))
        except (ApprovalError, WorkspaceError) as error:
            return await self._finish(scope, id, claim, "failed", error.code)
        except (ValueError, KeyError, RunError, WorkspaceReadError, SQLAlchemyError) as error:
            reason = (
                "unavailable"
                if isinstance(error, (WorkspaceReadError, SQLAlchemyError))
                else "invalid_payload"
            )
            return await self._finish(scope, id, claim, "failed", reason)

        async with self._repo.transaction(
            scope, lock_grant=self._mode == "live", lock_owner=True
        ) as (db, grant, now):
            row = await self._repo.owned(db, scope, id)
            now = await self._repo.clock(db)
            settle(db, row, now)
            if row.claim != claim or row.status != "checking":
                return self._view(row)
            if row.expires_at <= now or not _same_grant(row, grant):
                terminate(db, row, "expired", now, "approval_or_grant_expired")
                return self._view(row)
            if self._mode == "live" and not self.available(email):
                terminate(db, row, "failed", now, "transport_disabled")
                return self._view(row)
            if session is not None:
                valid = await db.scalar(
                    select(LoginSession.id)
                    .where(
                        scope.owns(LoginSession.user_id),
                        LoginSession.id == session.id,
                        LoginSession.revoked_at.is_(None),
                        LoginSession.expires_at > func.clock_timestamp(),
                        LoginSession.last_activity_at
                        > func.clock_timestamp() - timedelta(seconds=session.idle_seconds),
                    )
                    .with_for_update()
                )
                now = await self._repo.clock(db)
                if valid is None or row.expires_at <= now:
                    terminate(db, row, "expired", now, "session_or_approval_expired")
                    return self._view(row)
            row.status, row.lease_until = "dispatching", now + CLAIM_TTL
            decision_event(db, row, "dispatching", now)
        if token is not None:
            try:
                await self._provider.dispatch(token, id, payload)
            except ApprovalError as error:
                outcome = "uncertain" if error.code == "uncertain" else "failed"
                return await self._finish(scope, id, claim, outcome, error.code)
            except (ValueError, TypeError, WorkspaceReadError):
                return await self._finish(scope, id, claim, "uncertain", "uncertain")
        return await self._finish(scope, id, claim, "succeeded")

    async def _finish(
        self, scope: OwnerScope, id: UUID, claim: UUID, status: str, reason: str | None = None
    ) -> ApprovalView:
        async with self._repo.transaction(scope) as (db, _, now):
            row = await self._repo.owned(db, scope, id)
            settle(db, row, now)
            if row.claim == claim:
                terminate(db, row, status, now, reason)
            return self._view(row)

    async def _reconcile(
        self, scope: OwnerScope, email: str, id: UUID, decision: ApprovalDecision
    ) -> ApprovalView:
        async with self._repo.transaction(scope, lock_grant=self._mode == "live") as (
            db,
            grant,
            now,
        ):
            row = await self._repo.owned(db, scope, id)
            self._validate(row, grant, email, decision)
            settle(db, row, now)
            if row.status != "uncertain" or row.payload is None or row.mode == "demo":
                return self._view(row)
            payload = self._open(row)
        capability: Capability = (
            "gmail_readonly" if isinstance(payload.action, Mail) else "calendar_write"
        )
        try:
            matched = await self._provider.reconcile(
                await self._token(scope, capability), id, payload
            )
        except (ValueError, WorkspaceReadError):
            raise ApprovalError("unavailable") from None
        async with self._repo.transaction(scope, lock_grant=True) as (db, grant, now):
            row = await self._repo.owned(db, scope, id)
            self._validate(row, grant, email, decision)
            settle(db, row, now)
            if row.status == "uncertain" and row.payload is not None:
                if matched:
                    decision_event(db, row, "reconciled", now)
                    terminate(db, row, "succeeded", now)
                else:
                    decision_event(db, row, "evidence_missing", now)
            return self._view(row)
