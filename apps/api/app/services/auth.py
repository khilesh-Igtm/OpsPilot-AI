from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from hashlib import sha256
from hmac import digest
from logging import getLogger
from re import fullmatch
from secrets import token_urlsafe
from uuid import UUID

from app.adapters.google_oidc import GoogleOIDC, InvalidIdentity
from app.core.settings import Settings
from app.db.database import Database
from app.db.ownership import OwnerScope
from app.models import LoginSession, OAuthTransaction, User
from app.repositories.auth import AuthRepository
from app.repositories.users import UserRepository

FLOW_TTL_SECONDS = 600
logger = getLogger("opspilot.auth")


def utc_now() -> datetime:
    return datetime.now(UTC)


def token_hash(token: str) -> str:
    return sha256(token.encode()).hexdigest()


def valid_token(value: str | None) -> bool:
    return (
        value is not None
        and len(value) == 43
        and fullmatch(r"[A-Za-z0-9_-]{43}", value) is not None
    )


def csrf_token(token: str) -> str:
    return digest(token.encode(), b"opspilot:csrf:v1", "sha256").hex()


@dataclass(frozen=True, slots=True)
class OAuthStart:
    url: str = field(repr=False)
    browser: str = field(repr=False)


@dataclass(frozen=True, slots=True)
class IssuedSession:
    token: str = field(repr=False)
    expires_at: datetime


class AuthService:
    def __init__(self, database: Database, provider: GoogleOIDC, settings: Settings) -> None:
        self.database = database
        self.provider = provider
        self.idle_timeout = timedelta(seconds=settings.session_idle_timeout_seconds)
        self.activity_interval = timedelta(seconds=settings.session_activity_interval_seconds)

    async def start(self) -> OAuthStart:
        state, browser, nonce, verifier = (token_urlsafe(32) for _ in range(4))
        url = await self.provider.authorization_url(state, nonce, verifier)
        now = datetime.now(UTC)
        flow = OAuthTransaction(
            state_hash=token_hash(state),
            browser_hash=token_hash(browser),
            nonce=nonce,
            verifier=verifier,
            expires_at=now + timedelta(seconds=FLOW_TTL_SECONDS),
        )
        async with self.database.sessions.begin() as session:
            AuthRepository(session).start(flow)
        return OAuthStart(url, browser)

    async def consume(self, state: str, browser: str) -> OAuthTransaction | None:
        if not valid_token(state) or not valid_token(browser):
            return None
        async with self.database.sessions.begin() as session:
            return await AuthRepository(session).consume(
                token_hash(state), token_hash(browser), datetime.now(UTC)
            )

    async def finish(
        self, flow: OAuthTransaction, code: str, previous: str, ttl: int
    ) -> IssuedSession:
        identity = await self.provider.authenticate(code, flow.nonce, flow.verifier)
        token = token_urlsafe(32)
        rotated = False
        async with self.database.sessions.begin() as session:
            user = await UserRepository(session).upsert_google(identity.subject, identity.profile)
            if user is None:
                raise InvalidIdentity
            now = utc_now().replace(microsecond=0)
            expires = now + timedelta(seconds=ttl)
            repository = AuthRepository(session)
            if valid_token(previous):
                rotated = await repository.revoke(token_hash(previous), now)
            repository.add_session(
                LoginSession(
                    user_id=user.id,
                    token_hash=token_hash(token),
                    created_at=now,
                    last_activity_at=now,
                    expires_at=expires,
                )
            )
        if rotated:
            logger.info("session_rotated")
        logger.info("session_created")
        return IssuedSession(token, expires)

    async def current_user(self, token: str) -> tuple[User, LoginSession] | None:
        now = utc_now()
        async with self.database.sessions() as session:
            return await AuthRepository(session).current_user(
                token_hash(token), now, now - self.idle_timeout
            )

    async def logout(self, token: str) -> None:
        async with self.database.sessions.begin() as session:
            revoked = await AuthRepository(session).revoke(token_hash(token), utc_now())
        if revoked:
            logger.info("session_revoked")

    async def list_sessions(self, scope: OwnerScope) -> list[LoginSession]:
        now = utc_now()
        async with self.database.sessions() as session:
            return await AuthRepository(session).list_active(scope, now, now - self.idle_timeout)

    async def record_activity(self, scope: OwnerScope, current: LoginSession) -> None:
        if utc_now() - current.last_activity_at < self.activity_interval:
            return
        async with self.database.sessions.begin() as session:
            repository = AuthRepository(session)
            # Read the clock after waiting for competing session writers.
            await repository.lock_session(current.id, scope)
            now = utc_now()
            await repository.touch(
                current.id,
                scope,
                now,
                now - self.idle_timeout,
                now - self.activity_interval,
            )

    async def revoke_session(self, scope: OwnerScope, session_id: UUID) -> bool:
        async with self.database.sessions.begin() as session:
            found, changed = await AuthRepository(session).revoke_owned(
                scope, session_id, utc_now()
            )
        if changed:
            logger.info("session_revoked")
        return found

    async def logout_all(self, scope: OwnerScope, token: str) -> bool:
        async with self.database.sessions.begin() as session:
            repository = AuthRepository(session)
            # The login upsert holds this same user row until the new session commits.
            await repository.lock_user(scope)
            now = utc_now()
            current = await repository.current_user(token_hash(token), now, now - self.idle_timeout)
            if current is None or current[0].id != scope.user_id:
                return False
            await repository.revoke_all(scope, now)
        logger.info("session_logout_all")
        return True
