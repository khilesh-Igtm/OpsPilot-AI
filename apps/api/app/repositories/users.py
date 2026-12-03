from dataclasses import dataclass
from uuid import UUID

from sqlalchemy import func, select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import User


@dataclass(frozen=True, slots=True)
class UserProfile:
    email: str
    email_verified: bool
    display_name: str | None = None
    avatar_url: str | None = None


class UserRepository:
    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    async def upsert_google(self, subject: str, profile: UserProfile) -> User | None:
        fields = {
            "email": profile.email,
            "email_verified": profile.email_verified,
            "display_name": profile.display_name,
            "avatar_url": profile.avatar_url,
        }
        statement = (
            insert(User)
            .values(google_sub=subject, **fields)
            .on_conflict_do_update(
                index_elements=[User.google_sub],
                set_={**fields, "updated_at": func.statement_timestamp()},
                where=User.is_active.is_(True),
            )
            .returning(User)
        )
        return (await self.session.scalars(statement)).one_or_none()

    async def create(self, *, google_sub: str, profile: UserProfile) -> User:
        user = User(
            google_sub=google_sub,
            email=profile.email,
            email_verified=profile.email_verified,
            display_name=profile.display_name,
            avatar_url=profile.avatar_url,
        )
        self.session.add(user)
        await self.session.flush()
        return user

    async def get_by_id(self, user_id: UUID) -> User | None:
        return await self.session.get(User, user_id)

    async def get_by_google_sub(self, google_sub: str) -> User | None:
        users = await self.session.scalars(select(User).where(User.google_sub == google_sub))
        return users.one_or_none()

    async def update_profile(self, user_id: UUID, profile: UserProfile) -> User | None:
        user = await self.get_by_id(user_id)
        if user is None:
            return None
        user.email = profile.email
        user.email_verified = profile.email_verified
        user.display_name = profile.display_name
        user.avatar_url = profile.avatar_url
        await self.session.flush()
        await self.session.refresh(user)
        return user
