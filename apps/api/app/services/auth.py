from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from hashlib import sha256
from hmac import digest
from re import fullmatch
from secrets import token_urlsafe

from app.adapters.google_oidc import GoogleOIDC, InvalidIdentity
from app.db.database import Database
from app.models import LoginSession, OAuthTransaction, User
from app.repositories.auth import AuthRepository
from app.repositories.users import UserRepository

FLOW_TTL_SECONDS = 600


def token_hash(token: str) -> str:
    return sha256(token.encode()).hexdigest()


def valid_token(value: str | None) -> bool:
    return value is not None and fullmatch(r"[A-Za-z0-9_-]{43}", value) is not None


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
    def __init__(self, database: Database, provider: GoogleOIDC) -> None:
        self.database = database
        self.provider = provider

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
            await AuthRepository(session).start(flow, now)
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
        async with self.database.sessions.begin() as session:
            user = await UserRepository(session).upsert_google(identity.subject, identity.profile)
            if user is None:
                raise InvalidIdentity
            now = datetime.now(UTC).replace(microsecond=0)
            expires = now + timedelta(seconds=ttl)
            repository = AuthRepository(session)
            if valid_token(previous):
                await repository.revoke(token_hash(previous), now)
            repository.add_session(
                LoginSession(
                    user_id=user.id,
                    token_hash=token_hash(token),
                    created_at=now,
                    expires_at=expires,
                )
            )
        return IssuedSession(token, expires)

    async def current_user(self, token: str) -> User | None:
        async with self.database.sessions() as session:
            return await AuthRepository(session).current_user(token_hash(token), datetime.now(UTC))

    async def logout(self, token: str) -> None:
        async with self.database.sessions.begin() as session:
            await AuthRepository(session).revoke(token_hash(token), datetime.now(UTC))
