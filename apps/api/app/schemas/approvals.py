from datetime import UTC, datetime, timedelta
from re import fullmatch
from typing import Annotated, Literal, Self
from uuid import UUID
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

EMAIL = r"[A-Za-z0-9.!#$%&'*+/=?^_`{|}~-]+@[A-Za-z0-9-]+(?:\.[A-Za-z0-9-]+)+"
TARGET = r"^[A-Za-z0-9_-]{1,160}$"
type Kind = Literal[
    "gmail_send", "gmail_reply", "calendar_create", "calendar_update", "calendar_cancel"
]
type Decision = Literal["approve", "reject", "edit", "reconcile"]


class PrivateModel(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, hide_input_in_errors=True)


def address(value: str) -> str:
    if len(value) > 254 or not fullmatch(EMAIL, value):
        raise ValueError("Use a single email address")
    return value


def recipients(values: list[str]) -> list[str]:
    validated = [address(value) for value in values]
    if len({value.lower() for value in validated}) != len(validated):
        raise ValueError("Duplicate recipient")
    return validated


class Mail(PrivateModel):
    kind: Literal["gmail_send", "gmail_reply"]
    to: list[str] = Field(min_length=1, max_length=5, repr=False)
    subject: str = Field(min_length=1, max_length=160, pattern=r"^[^\r\n\x00]+$", repr=False)
    body: str = Field(min_length=1, max_length=4000, repr=False)
    target: str | None = Field(default=None, pattern=TARGET, repr=False)

    @model_validator(mode="after")
    def validate_message(self) -> Self:
        recipients(self.to)
        if (
            (self.kind == "gmail_reply") != (self.target is not None)
            or (self.kind == "gmail_reply" and len(self.to) != 1)
            or not self.body.strip()
            or "\x00" in self.body
        ):
            raise ValueError("Invalid mail proposal")
        self.body.encode("utf-8")
        self.subject.encode("utf-8")
        return self


class Meeting(PrivateModel):
    kind: Literal["calendar_create", "calendar_update"]
    title: str = Field(min_length=1, max_length=160, repr=False)
    description: str = Field(default="", max_length=2000, repr=False)
    start: datetime
    end: datetime
    zone: str = Field(pattern=r"^[A-Za-z0-9_+\-/]{1,64}$")
    attendees: list[str] = Field(default_factory=list, max_length=5, repr=False)
    notifications: Literal["all", "none"]
    target: str | None = Field(default=None, pattern=TARGET, repr=False)

    @field_validator("start", "end", mode="before")
    @classmethod
    def timestamp_only(cls, value: object) -> object:
        if isinstance(value, datetime):
            return value
        if isinstance(value, str) and fullmatch(
            r"\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(?:\.\d{1,6})?(?:Z|[+-]\d{2}:\d{2})", value
        ):
            return datetime.fromisoformat(value)
        raise ValueError("Use an ISO timestamp with an offset")

    @model_validator(mode="after")
    def validate_event(self) -> Self:
        recipients(self.attendees)
        try:
            zone = ZoneInfo(self.zone)
        except (ZoneInfoNotFoundError, ValueError):
            raise ValueError("Invalid timezone") from None
        if (
            self.start.utcoffset() is None
            or self.end.utcoffset() is None
            or not 2000 <= self.start.year <= 2100
            or not 2000 <= self.end.year <= 2100
            or self.start.astimezone(zone).utcoffset() != self.start.utcoffset()
            or self.end.astimezone(zone).utcoffset() != self.end.utcoffset()
            or not timedelta(minutes=1)
            <= (self.end.astimezone(UTC) - self.start.astimezone(UTC))
            <= timedelta(hours=8)
            or (self.kind == "calendar_update") != (self.target is not None)
            or (self.kind == "calendar_update" and self.attendees)
            or (self.attendees and self.notifications != "all")
        ):
            raise ValueError("Invalid event proposal")
        self.title.encode("utf-8")
        self.description.encode("utf-8")
        return self


class Cancel(PrivateModel):
    kind: Literal["calendar_cancel"]
    target: str = Field(pattern=TARGET, repr=False)
    notifications: Literal["all", "none"]


type Action = Annotated[Mail | Meeting | Cancel, Field(discriminator="kind")]


class EventPreview(PrivateModel):
    title: str = Field(max_length=160, repr=False)
    description: str = Field(max_length=2000, repr=False)
    zone: str = Field(max_length=64)
    start: datetime
    end: datetime
    attendees: list[str] = Field(max_length=5, repr=False)


class EventBefore(EventPreview):
    etag: str = Field(min_length=1, max_length=160, repr=False)


class ReplyBefore(PrivateModel):
    thread: str = Field(pattern=TARGET, repr=False)
    message_header: str = Field(max_length=254, repr=False)
    references: str = Field(max_length=1000, repr=False)


class ApprovedPayload(PrivateModel):
    action: Action = Field(repr=False)
    account_email: str | None = Field(default=None, max_length=254, repr=False)
    event: EventBefore | None = Field(default=None, repr=False)
    reply: ReplyBefore | None = Field(default=None, repr=False)


class NewApprovals(PrivateModel):
    actions: list[Action] = Field(min_length=1, max_length=2, repr=False)

    @model_validator(mode="after")
    def distinct_providers(self) -> Self:
        if len(self.actions) == 2 and (
            self.actions[0].kind.split("_")[0] == self.actions[1].kind.split("_")[0]
        ):
            raise ValueError("Choose one proposal per service")
        return self


class ApprovalDecision(PrivateModel):
    decision: Decision
    version: int = Field(ge=1, le=100)
    digest: str = Field(pattern=r"^[a-f0-9]{64}$")
    action: Action | None = Field(default=None, repr=False)
    confirm: bool = False

    @model_validator(mode="after")
    def edit_only(self) -> Self:
        if (self.action is not None) != (self.decision == "edit"):
            raise ValueError("Only edit takes a replacement")
        if self.confirm != (self.decision == "approve"):
            raise ValueError("An approval requires explicit confirmation")
        return self


class ApprovalPreview(PrivateModel):
    action: Action = Field(repr=False)
    event: EventPreview | None = Field(repr=False)
    thread: str | None = Field(repr=False)


class ApprovalView(PrivateModel):
    id: UUID
    run_id: UUID
    kind: Kind
    version: int
    digest: str
    status: str
    mode: str
    expires_at: datetime
    updated_at: datetime
    reason: str | None
    payload: ApprovalPreview | None = Field(repr=False)
