from asyncio import CancelledError, timeout
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from datetime import UTC, datetime, timedelta
from logging import getLogger
from time import perf_counter
from typing import Literal
from uuid import UUID, uuid4

from fastapi import HTTPException
from pydantic import BaseModel
from sqlalchemy import case, delete, literal, select, union_all
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.sql.selectable import Subquery

from app.db.database import Database
from app.db.ownership import OwnerScope
from app.models import Approval, ApprovalAudit, WorkflowRun, WorkspaceActivity
from app.services.tool_runner import ToolOperation

RETENTION = timedelta(days=7)
TOOL_NAMES = frozenset(
    {
        "calculate",
        "get_current_time",
        "gmail_search",
        "gmail_follow_ups",
        "gmail_message",
        "gmail_thread",
        "calendar_list_events",
        "calendar_get_event",
        "calendar_availability",
        "calendar_conflicts",
        "calendar_slots",
        "calendar_email_context",
    }
)
Source = Literal["workspace", "agent", "approval"]


class Execution(BaseModel):
    id: UUID
    source: Source
    workflow: str
    status: str
    mode: str
    created_at: datetime
    updated_at: datetime
    duration_ms: int | None = None


class AuditEvent(BaseModel):
    id: UUID
    execution_id: UUID
    source: Source
    event: str
    created_at: datetime
    version: int | None


def safe_tools(operations: tuple[ToolOperation, ...] | list[ToolOperation]) -> list[dict[str, str]]:
    return [
        {"name": op.name, "status": op.status} for op in operations[:16] if op.name in TOOL_NAMES
    ]


def executions(owner: OwnerScope, now: datetime) -> Subquery:
    return union_all(
        select(
            WorkspaceActivity.id,
            literal("workspace").label("source"),
            WorkspaceActivity.workflow,
            WorkspaceActivity.status,
            literal("live").label("mode"),
            WorkspaceActivity.created_at,
            WorkspaceActivity.created_at.label("updated_at"),
            WorkspaceActivity.duration_ms,
        ).where(
            owner.owns(WorkspaceActivity.owner_id), WorkspaceActivity.created_at > now - RETENTION
        ),
        select(
            WorkflowRun.id,
            literal("agent"),
            literal("agent_tools"),
            case((WorkflowRun.status == "done", "succeeded"), else_=WorkflowRun.status),
            WorkflowRun.mode,
            WorkflowRun.created_at,
            WorkflowRun.updated_at,
            literal(None),
        ).where(owner.owns(WorkflowRun.owner_id), WorkflowRun.expires_at > now),
        select(
            Approval.id,
            literal("approval"),
            Approval.kind,
            case(
                (
                    (Approval.status.in_(("pending", "checking"))) & (Approval.expires_at <= now),
                    "expired",
                ),
                else_=Approval.status,
            ),
            Approval.mode,
            Approval.created_at,
            Approval.updated_at,
            literal(None),
        ).where(owner.owns(Approval.owner_id), Approval.updated_at > now - RETENTION),
    ).subquery()


def audit_events(owner: OwnerScope, now: datetime) -> Subquery:
    return union_all(
        select(
            ApprovalAudit.id,
            ApprovalAudit.approval_id.label("execution_id"),
            literal("approval").label("source"),
            ApprovalAudit.event,
            ApprovalAudit.created_at,
            ApprovalAudit.version,
        )
        .join(Approval, Approval.id == ApprovalAudit.approval_id)
        .where(
            owner.owns(Approval.owner_id),
            ApprovalAudit.created_at > now - RETENTION,
        ),
        select(
            WorkflowRun.id,
            WorkflowRun.id,
            literal("agent"),
            case((WorkflowRun.status == "done", "succeeded"), else_=WorkflowRun.status),
            WorkflowRun.updated_at,
            literal(None),
        ).where(
            owner.owns(WorkflowRun.owner_id),
            WorkflowRun.expires_at > now,
            WorkflowRun.updated_at > now - RETENTION,
            WorkflowRun.status.in_(("done", "failed", "uncertain")),
        ),
        select(
            WorkspaceActivity.id,
            WorkspaceActivity.id,
            literal("workspace"),
            WorkspaceActivity.status,
            WorkspaceActivity.created_at,
            literal(None),
        ).where(
            owner.owns(WorkspaceActivity.owner_id), WorkspaceActivity.created_at > now - RETENTION
        ),
    ).subquery()


def execution_view(data: object) -> Execution:
    execution = Execution.model_validate(data)
    if execution.source == "workspace" and execution.duration_ms is not None:
        execution.updated_at = execution.created_at + timedelta(milliseconds=execution.duration_ms)
    if execution.source != "workspace" and execution.status in {
        "succeeded",
        "failed",
        "rejected",
        "uncertain",
    }:
        execution.duration_ms = max(
            0, round((execution.updated_at - execution.created_at).total_seconds() * 1000)
        )
    return execution


@asynccontextmanager
async def record_workspace(
    database: Database | None, owner: OwnerScope, workflow: str
) -> AsyncIterator[list[ToolOperation]]:
    operations: list[ToolOperation] = []
    start = perf_counter()
    at = datetime.now(UTC)
    status = "succeeded"
    failure: str | None = None
    admitted = True
    try:
        yield operations
    except CancelledError:
        status, failure = "failed", "cancelled"
        raise
    except HTTPException as error:
        admitted = bool(operations) or not (error.headers or {}).get("Retry-After")
        status = "failed"
        failure = {
            403: "permission_denied",
            404: "not_found",
            409: "conflict",
            422: "invalid_request",
            429: "rate_limited",
            504: "timeout",
        }.get(error.status_code, "workflow_unavailable")
        raise
    except Exception:
        status, failure = "failed", "workflow_unavailable"
        raise
    finally:
        if admitted and database is not None:
            try:
                async with timeout(1), database.sessions.begin() as session:
                    session.add(
                        WorkspaceActivity(
                            id=uuid4(),
                            owner_id=owner.user_id,
                            workflow=workflow,
                            status=status,
                            failure=failure,
                            created_at=at,
                            duration_ms=round((perf_counter() - start) * 1000),
                            tools=safe_tools(operations),
                        )
                    )
            except (SQLAlchemyError, TimeoutError):
                getLogger("opspilot.activity").warning("Workspace history record unavailable")


async def clean_activity(session: AsyncSession, now: datetime, batch: int) -> None:
    ids = (
        select(WorkspaceActivity.id)
        .where(WorkspaceActivity.created_at <= now - RETENTION)
        .order_by(WorkspaceActivity.created_at)
        .limit(batch)
        .with_for_update(skip_locked=True)
    )
    await session.execute(delete(WorkspaceActivity).where(WorkspaceActivity.id.in_(ids)))
