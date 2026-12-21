from collections.abc import AsyncIterator
from contextlib import asynccontextmanager, suppress
from dataclasses import dataclass
from datetime import timedelta
from json import dumps
from os import urandom
from secrets import token_urlsafe
from uuid import UUID, uuid4

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from pydantic import BaseModel, SecretStr
from sqlalchemy import delete
from sqlalchemy.exc import SQLAlchemyError

from app.adapters.google_workspace import (
    SCOPES,
    Capability,
    TokenSet,
    WorkspaceError,
    WorkspaceProvider,
)
from app.db.ownership import OwnerScope
from app.models import WorkspaceConsent, WorkspaceGrant
from app.repositories.approvals import redact_disconnected
from app.repositories.workspace import WorkspaceRepository
from app.services.auth import token_hash, utc_now


class Credentials(BaseModel):
    access: SecretStr
    refresh: SecretStr


class WorkspaceCipher:
    def __init__(self, key: bytes) -> None:
        self._cipher = AESGCM(key)

    def seal(self, owner: UUID, purpose: bytes, value: bytes) -> bytes:
        nonce = urandom(12)
        return nonce + self._cipher.encrypt(nonce, value, b"workspace:v1:" + owner.bytes + purpose)

    def open(self, owner: UUID, purpose: bytes, value: bytes) -> bytes:
        if not 28 <= len(value) <= 32768:
            raise WorkspaceError("unavailable")
        try:
            return self._cipher.decrypt(
                value[:12], value[12:], b"workspace:v1:" + owner.bytes + purpose
            )
        except (InvalidTag, ValueError):
            raise WorkspaceError("unavailable") from None


class WorkspaceStatus(BaseModel):
    status: str
    gmail: bool = False
    calendar: bool = False
    gmail_readonly: bool = False
    gmail_agent_enabled: bool = False
    calendar_events: bool = False
    calendar_agent_enabled: bool = False
    gmail_send: bool = False
    calendar_write: bool = False
    approvals_enabled: bool = False


@dataclass(frozen=True, slots=True)
class Claim:
    scope: OwnerScope
    token: UUID


def capabilities(grant: WorkspaceGrant) -> set[Capability]:
    return {name for name in SCOPES if getattr(grant, name) is True}


class WorkspaceService:
    def __init__(
        self,
        repository: WorkspaceRepository,
        provider: WorkspaceProvider,
        cipher: WorkspaceCipher,
    ) -> None:
        self._repo = repository
        self._provider = provider
        self._cipher = cipher

    async def status(self, scope: OwnerScope) -> WorkspaceStatus:
        grant = await self._repo.read(scope)
        if grant is not None and grant.status == "connected":
            # Google can revoke the project grant before the cached access token expires.
            try:
                await self._refresh(scope, capability=None)
            except WorkspaceError as error:
                grant = await self._repo.read(scope)
                if grant is not None and grant.status == "connected":
                    raise error from None
            else:
                grant = await self._repo.read(scope)
        if grant is None:
            return WorkspaceStatus(status="disconnected")
        active = grant.status == "connected"
        return WorkspaceStatus(
            status=grant.status,
            gmail=active and (grant.gmail or grant.gmail_readonly),
            calendar=active and grant.calendar,
            gmail_readonly=active and grant.gmail_readonly,
            calendar_events=active and grant.calendar_events,
            gmail_send=active and grant.gmail_send,
            calendar_write=active and grant.calendar_write,
        )

    async def start(self, scope: OwnerScope, session_id: UUID, capability: Capability) -> str:
        state, nonce, verifier = (token_urlsafe(32) for _ in range(3))
        digest = token_hash(state)
        async with self._repo.locked(scope, create=True) as (session, grant, now):
            assert grant is not None
            if (grant.lease_until and grant.lease_until > now) or grant.status == "revoking":
                raise WorkspaceError("busy")
            grant.version += 1
            await session.execute(
                delete(WorkspaceConsent).where(scope.owns(WorkspaceConsent.owner_id))
            )
            session.add(
                WorkspaceConsent(
                    owner_id=scope.user_id,
                    session_id=session_id,
                    version=grant.version,
                    state_hash=digest,
                    nonce=nonce,
                    verifier=self._cipher.seal(scope.user_id, digest.encode(), verifier.encode()),
                    capability=capability,
                    expires_at=now + timedelta(minutes=10),
                )
            )
        return self._provider.authorization_url(state, nonce, verifier, capability)

    async def consume(self, scope: OwnerScope, session_id: UUID, state: str) -> WorkspaceConsent:
        flow = await self._repo.consume(scope, session_id, token_hash(state))
        if flow is None:
            raise WorkspaceError("invalid")
        return flow

    @asynccontextmanager
    async def _claim(
        self, scope: OwnerScope, *, version: int | None = None
    ) -> AsyncIterator[tuple[Claim, WorkspaceGrant]]:
        token = uuid4()
        async with self._repo.locked(scope) as (_, grant, now):
            if grant is None:
                raise WorkspaceError("reconnect")
            if version is not None and (grant.version != version or grant.status == "revoking"):
                raise WorkspaceError("invalid")
            if grant.lease_until is not None and grant.lease_until > now:
                raise WorkspaceError("busy")
            grant.claim = token
            grant.lease_until = now + timedelta(seconds=20)
        claim = Claim(scope, token)
        try:
            yield claim, grant
        finally:
            with suppress(SQLAlchemyError, TimeoutError):
                async with self._repo.locked(scope) as (_, current, _):
                    if current is not None and current.claim == token:
                        current.claim = None
                        current.lease_until = None

    def _credentials(self, grant: WorkspaceGrant) -> Credentials:
        if grant.ciphertext is None:
            raise WorkspaceError("reconnect")
        try:
            return Credentials.model_validate_json(
                self._cipher.open(grant.owner_id, b"tokens", grant.ciphertext)
            )
        except ValueError:
            raise WorkspaceError("unavailable") from None

    @staticmethod
    def _granted(
        tokens: TokenSet, required: set[Capability], permitted: set[Capability]
    ) -> set[Capability]:
        if tokens.scopes is None:
            return required
        actual = {name for name, uri in SCOPES.items() if uri in tokens.scopes}
        # Google may omit the redundant metadata scope from an incremental grant.
        if "gmail_readonly" in actual:
            if "gmail" in permitted:
                actual.add("gmail")
            else:
                actual.discard("gmail")
        if not required <= actual:
            raise WorkspaceError("insufficient")
        # Incremental Google consent can return previously granted OAuth scopes.
        # Only expose capabilities requested by this application for this account.
        return actual & permitted

    @asynccontextmanager
    async def _fenced(self, claim: Claim, *, redact: bool = False) -> AsyncIterator[WorkspaceGrant]:
        async with self._repo.locked(claim.scope) as (session, grant, now):
            if (
                grant is None
                or grant.claim != claim.token
                or grant.lease_until is None
                or grant.lease_until <= now
            ):
                raise WorkspaceError("busy")
            yield grant
            if redact:
                await redact_disconnected(session, claim.scope, now)

    async def _save(
        self,
        claim: Claim,
        tokens: TokenSet,
        refresh: SecretStr,
        granted: set[Capability],
    ) -> None:
        raw = dumps(
            {
                "access": tokens.access.get_secret_value(),
                "refresh": refresh.get_secret_value(),
            },
            ensure_ascii=True,
        ).encode()
        cipher = self._cipher.seal(claim.scope.user_id, b"tokens", raw)
        if len(cipher) > 32768:
            raise WorkspaceError("unavailable")
        async with self._fenced(claim) as grant:
            grant.status = "connected"
            grant.gmail, grant.calendar = "gmail" in granted, "calendar" in granted
            grant.gmail_readonly = "gmail_readonly" in granted
            grant.calendar_events = "calendar_events" in granted
            grant.gmail_send = "gmail_send" in granted
            grant.calendar_write = "calendar_write" in granted
            grant.ciphertext = cipher
            grant.expires_at = utc_now() + timedelta(seconds=tokens.expires_in)

    async def finish(
        self,
        scope: OwnerScope,
        flow: WorkspaceConsent,
        code: str,
        subject: str,
    ) -> None:
        if flow.capability not in SCOPES:
            raise WorkspaceError("invalid")
        async with self._claim(scope, version=flow.version) as (claim, grant):
            verifier = self._cipher.open(scope.user_id, flow.state_hash.encode(), flow.verifier)
            authorized = await self._provider.exchange(code, flow.nonce, verifier.decode("ascii"))
            if authorized.subject != subject:
                raise WorkspaceError("account_mismatch")
            prior = capabilities(grant)
            target: set[Capability] = {flow.capability}
            permitted = prior | target
            required = permitted if grant.status == "connected" else target
            tokens = authorized.tokens
            if tokens.scopes is None:
                raise WorkspaceError("insufficient")
            approved = self._granted(tokens, required, permitted)
            refresh = tokens.refresh
            if refresh is None and approved == prior and grant.status == "connected":
                refresh = self._credentials(grant).refresh
            if refresh is None:
                raise WorkspaceError("reconnect")
            await self._save(claim, tokens, refresh, approved)

    async def access_token(
        self, scope: OwnerScope, capability: Capability, *, rejected: SecretStr | None = None
    ) -> SecretStr:
        grant = await self._repo.read(scope)
        self._require(grant, capability)
        assert grant is not None
        if grant.expires_at and grant.expires_at > utc_now() + timedelta(seconds=60):
            access = self._credentials(grant).access
            if access != rejected:
                return access
        return await self._refresh(scope, capability, rejected=rejected)

    async def _refresh(
        self, scope: OwnerScope, capability: Capability | None, *, rejected: SecretStr | None = None
    ) -> SecretStr:
        async with self._claim(scope) as (claim, current):
            self._require(current, capability)
            credentials = self._credentials(current)
            if (
                capability is not None
                and current.expires_at
                and current.expires_at > utc_now() + timedelta(seconds=60)
                and credentials.access != rejected
            ):
                return credentials.access
            try:
                fresh = await self._provider.refresh(credentials.refresh)
                allowed = capabilities(current)
                self._granted(fresh, allowed, allowed)
            except WorkspaceError as error:
                if error.code in {"reconnect", "insufficient"}:
                    async with self._fenced(claim, redact=True) as revoked:
                        revoked.status = "reconnect"
                        if error.code == "reconnect":
                            revoked.ciphertext = None
                        revoked.expires_at = None
                raise
            await self._save(claim, fresh, fresh.refresh or credentials.refresh, allowed)
            return fresh.access

    @staticmethod
    def _require(grant: WorkspaceGrant | None, capability: Capability | None) -> None:
        if grant is None or grant.status != "connected":
            raise WorkspaceError("reconnect")
        if (
            capability is not None
            and capability not in capabilities(grant)
            and not (capability == "gmail" and grant.gmail_readonly)
        ):
            raise WorkspaceError("insufficient")

    async def disconnect(self, scope: OwnerScope) -> None:
        async with self._repo.locked(scope) as (_, grant, _):
            if grant is None:
                return
        async with self._claim(scope) as (claim, current):
            async with self._fenced(claim, redact=True) as grant:
                grant.version += 1
                grant.status = "revoking"
                grant.gmail = grant.calendar = False
                grant.gmail_readonly = False
                grant.calendar_events = False
                grant.gmail_send = grant.calendar_write = False
            if current.ciphertext is not None:
                await self._provider.revoke(self._credentials(current).refresh)
            async with self._fenced(claim) as grant:
                grant.status = "disconnected"
                grant.ciphertext = None
                grant.expires_at = None
