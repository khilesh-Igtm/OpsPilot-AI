from asyncio import timeout
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from datetime import UTC, datetime
from typing import Annotated, cast

from fastapi import APIRouter, Query, Request, Response
from pydantic import BaseModel
from sqlalchemy import func, select
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.authentication import PRIVATE
from app.api.authorization import CurrentOwner, parse_resource_id, resource_not_found
from app.api.workspace_read import read_error
from app.db.database import get_database
from app.models import Approval, WorkflowRun, WorkspaceActivity
from app.repositories.activity import (
    AuditEvent,
    Execution,
    Source,
    audit_events,
    execution_view,
    executions,
)
from app.repositories.runs import RunError
from app.services.runs import RunService

router = APIRouter(prefix="/api/v1/dashboard", tags=["dashboard"])
Limit = Annotated[int, Query(ge=1, le=50)]
Offset = Annotated[int, Query(ge=0, le=5000)]


class Page[Item: BaseModel](BaseModel):
    items: list[Item]
    next_offset: int | None


class Overview(BaseModel):
    retained_executions: int
    pending_approvals: int
    completed: int
    recent: list[Execution]


class ExecutionDetail(BaseModel):
    execution: Execution
    failure: str | None
    tools: list[dict[str, str]]
    audit: list[AuditEvent]


@asynccontextmanager
async def reading(request: Request, response: Response) -> AsyncIterator[AsyncSession]:
    database = get_database(request)
    if database is None:
        raise read_error(503, "history_unavailable")
    try:
        async with timeout(4), database.sessions() as session:
            yield session
    except (SQLAlchemyError, TimeoutError):
        raise read_error(503, "history_unavailable") from None
    response.headers.update(PRIVATE)


@router.get("")
async def overview(request: Request, response: Response, owner: CurrentOwner) -> Overview:
    rows = executions(owner.scope, datetime.now(UTC))
    async with reading(request, response) as session:
        counts = await session.execute(
            select(
                func.count(),
                func.count().filter(rows.c.status.in_(("pending", "checking"))),
                func.count().filter(rows.c.status == "succeeded"),
            ).select_from(rows)
        )
        total, pending, completed = counts.one()
        recent = await session.execute(
            select(rows)
            .order_by(
                rows.c.created_at.desc(),
                rows.c.id.desc(),
                rows.c.source,
            )
            .limit(5)
        )
        return Overview(
            retained_executions=total,
            pending_approvals=pending,
            completed=completed,
            recent=[execution_view(row) for row in recent.mappings()],
        )


@router.get("/executions")
async def history(
    request: Request,
    response: Response,
    owner: CurrentOwner,
    limit: Limit = 20,
    offset: Offset = 0,
    source: Source | None = None,
    status: Annotated[str | None, Query(max_length=16, pattern=r"^[a-z]+$")] = None,
    workflow: Annotated[str | None, Query(max_length=32, pattern=r"^[a-z_]+$")] = None,
) -> Page[Execution]:
    rows = executions(owner.scope, datetime.now(UTC))
    query = select(rows)
    if source is not None:
        query = query.where(rows.c.source == source)
    if status is not None:
        query = query.where(rows.c.status == status)
    if workflow is not None:
        query = query.where(rows.c.workflow == workflow)
    async with reading(request, response) as session:
        result = await session.execute(
            query.order_by(
                rows.c.created_at.desc(),
                rows.c.id.desc(),
                rows.c.source,
            )
            .offset(offset)
            .limit(limit + 1)
        )
        items = [execution_view(row) for row in result.mappings()]
    return Page(
        items=items[:limit],
        next_offset=offset + limit if len(items) > limit and offset + limit <= 5000 else None,
    )


@router.get("/audit")
async def audit(
    request: Request,
    response: Response,
    owner: CurrentOwner,
    limit: Limit = 20,
    offset: Offset = 0,
) -> Page[AuditEvent]:
    rows = audit_events(owner.scope, datetime.now(UTC))
    async with reading(request, response) as session:
        result = await session.execute(
            select(rows)
            .order_by(
                rows.c.created_at.desc(),
                rows.c.id.desc(),
                rows.c.source,
            )
            .offset(offset)
            .limit(limit + 1)
        )
        items = [AuditEvent.model_validate(row) for row in result.mappings()]
    return Page(
        items=items[:limit],
        next_offset=offset + limit if len(items) > limit and offset + limit <= 5000 else None,
    )


@router.get("/executions/{source}/{execution_id}")
async def detail(
    source: Source,
    execution_id: str,
    request: Request,
    response: Response,
    owner: CurrentOwner,
) -> ExecutionDetail:
    uid = parse_resource_id(execution_id, "Execution")
    now = datetime.now(UTC)
    rows, events = executions(owner.scope, now), audit_events(owner.scope, now)
    tools: list[dict[str, str]] = []
    async with reading(request, response) as session:
        row = (
            (
                await session.execute(
                    select(rows).where(
                        rows.c.id == uid,
                        rows.c.source == source,
                    )
                )
            )
            .mappings()
            .one_or_none()
        )
        if row is None:
            raise resource_not_found("Execution")
        execution = execution_view(row)
        if source == "workspace":
            record = (
                await session.execute(
                    select(WorkspaceActivity.failure, WorkspaceActivity.tools).where(
                        owner.scope.owns(WorkspaceActivity.owner_id), WorkspaceActivity.id == uid
                    )
                )
            ).one_or_none()
            if record is None:
                raise resource_not_found("Execution")
            failure, tools = record
        elif source == "approval":
            failure = await session.scalar(
                select(Approval.reason).where(
                    owner.scope.owns(Approval.owner_id),
                    Approval.id == uid,
                )
            )
        else:
            failure = await session.scalar(
                select(WorkflowRun.failure).where(
                    owner.scope.owns(WorkflowRun.owner_id),
                    WorkflowRun.id == uid,
                )
            )
        audit_rows = await session.execute(
            select(events)
            .where(
                events.c.execution_id == uid,
                events.c.source == source,
            )
            .order_by(events.c.created_at, events.c.id)
            .limit(50)
        )
        timeline = [AuditEvent.model_validate(event) for event in audit_rows.mappings()]
    if source == "agent":
        runs = cast(RunService | None, request.app.state.runs)
        if runs is not None:
            try:
                async with timeout(4):
                    tools = await runs.activity_tools(owner.scope, uid)
            except (RunError, SQLAlchemyError, TimeoutError):
                raise read_error(503, "history_detail_unavailable") from None
    return ExecutionDetail(execution=execution, failure=failure, tools=tools, audit=timeline)
