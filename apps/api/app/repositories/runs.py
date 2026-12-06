from asyncio import timeout
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Literal
from uuid import UUID, uuid4

from sqlalchemy import delete, func, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import undefer

from app.db.database import Database
from app.db.ownership import OwnerScope
from app.models import User, WorkflowRun

type RunMode = Literal["demo", "live"]
STATE_VERSION = 1
MAX_RUN_BYTES = 512 * 1024
MAX_OWNER_RUNS = 20
BOUNDARY_LEASE = timedelta(seconds=2)


class RunError(Exception):
    def __init__(self, code: str) -> None:
        super().__init__(code)
        self.code = code


@dataclass(frozen=True, slots=True)
class RunClaim:
    scope: OwnerScope
    run_id: UUID
    thread_id: UUID
    token: UUID
    seconds: float
    checkpoint_id: str | None


class RunRepository:
    def __init__(self, database: Database) -> None:
        self._database = database

    @asynccontextmanager
    async def _transaction(self) -> AsyncIterator[AsyncSession]:
        async with timeout(5), self._database.sessions.begin() as session:
            yield session

    @staticmethod
    async def _now(session: AsyncSession) -> datetime:
        now = await session.scalar(select(func.clock_timestamp()))
        assert isinstance(now, datetime)
        return now

    @staticmethod
    async def _owned(
        session: AsyncSession,
        scope: OwnerScope,
        run_id: UUID,
        *,
        lock: bool = False,
        payload: bool = False,
    ) -> WorkflowRun:
        query = select(WorkflowRun).where(
            scope.owns(WorkflowRun.owner_id), WorkflowRun.id == run_id
        )
        if lock:
            query = query.with_for_update()
        if payload:
            query = query.options(undefer(WorkflowRun.payload))
        run = await session.scalar(query)
        if run is None:
            raise RunError("run_not_found")
        return run

    async def create(
        self,
        scope: OwnerScope,
        *,
        run_id: UUID,
        thread_id: UUID,
        mode: RunMode,
        payload: bytes,
        retention: int,
    ) -> WorkflowRun:
        async with self._transaction() as session:
            owner = await session.scalar(
                select(User.id).where(scope.owns(User.id), User.is_active).with_for_update()
            )
            if owner is None:
                raise RunError("run_not_found")
            now = await self._now(session)
            count = await session.scalar(
                select(func.count())
                .select_from(WorkflowRun)
                .where(
                    scope.owns(WorkflowRun.owner_id),
                )
            )
            if count is not None and count >= MAX_OWNER_RUNS:
                raise RunError("run_capacity")
            run = WorkflowRun(
                id=run_id,
                thread_id=thread_id,
                owner_id=scope.user_id,
                mode=mode,
                status="ready",
                state_version=STATE_VERSION,
                created_at=now,
                updated_at=now,
                expires_at=now + timedelta(seconds=retention),
                in_node=False,
                payload=payload,
            )
            session.add(run)
            return run

    async def read(self, scope: OwnerScope, run_id: UUID) -> WorkflowRun:
        async with self._transaction() as session:
            run = await self._owned(session, scope, run_id, lock=True, payload=True)
            now = await self._now(session)
            if run.expires_at <= now:
                raise RunError("run_not_found")
            self._reconcile(run, now)
            return run

    @staticmethod
    def _reconcile(run: WorkflowRun, now: datetime) -> None:
        if run.status in {"done", "failed", "uncertain"}:
            return
        if run.lease_until is not None and run.lease_until > now:
            return
        if run.in_node:
            run.status, run.failure = "uncertain", "run_interrupted"
        elif run.deadline_at is not None and run.deadline_at <= now:
            run.status, run.failure = "failed", "run_deadline"
        elif run.status == "running":
            run.status = "ready"
        else:
            return
        run.claim_token = None
        run.lease_until = None
        run.in_node = False
        run.updated_at = now

    async def claim(
        self,
        scope: OwnerScope,
        run_id: UUID,
        mode: RunMode,
        timeout_seconds: float,
    ) -> RunClaim:
        async with self._transaction() as session:
            run = await self._owned(session, scope, run_id, lock=True)
            now = await self._now(session)
            if run.expires_at <= now:
                raise RunError("run_not_found")
            self._reconcile(run, now)
            if run.mode != mode or run.state_version != STATE_VERSION:
                code = "run_incompatible"
            elif run.status == "running":
                code = "run_busy"
            elif run.status != "ready":
                code = "run_terminal"
            else:
                deadline = run.deadline_at or min(
                    now + timedelta(seconds=timeout_seconds), run.expires_at
                )
                token = uuid4()
                run.deadline_at = deadline
                run.claim_token = token
                run.lease_until = min(now + BOUNDARY_LEASE, deadline)
                run.status = "running"
                run.updated_at = now
                return RunClaim(
                    scope,
                    run.id,
                    run.thread_id,
                    token,
                    (deadline - now).total_seconds(),
                    run.checkpoint_id,
                )
        # Commit any stale-claim reconciliation before returning the conflict.
        raise RunError(code)

    @asynccontextmanager
    async def fenced(
        self,
        claim: RunClaim,
        *,
        payload: bool = False,
        require_valid: bool = True,
    ) -> AsyncIterator[tuple[WorkflowRun, datetime]]:
        async with self._transaction() as session:
            run = await self._owned(session, claim.scope, claim.run_id, lock=True, payload=payload)
            now = await self._now(session)
            if (
                run.thread_id != claim.thread_id
                or run.claim_token != claim.token
                or (
                    require_valid
                    and (run.lease_until is None or run.lease_until <= now or run.expires_at <= now)
                )
            ):
                raise RunError("run_busy")
            yield run, now

    async def begin_node(self, claim: RunClaim) -> None:
        async with self.fenced(claim) as (run, now):
            assert run.deadline_at is not None
            if run.status != "running" or run.in_node or run.deadline_at <= now:
                raise RunError("run_busy")
            run.in_node = True
            run.lease_until = run.deadline_at
            run.updated_at = now

    async def release(self, claim: RunClaim) -> None:
        async with self.fenced(claim, require_valid=False) as (run, now):
            run.lease_until = None
            run.claim_token = None
            self._reconcile(run, now)

    async def remove(self, scope: OwnerScope, run_id: UUID) -> None:
        async with self._transaction() as session:
            run = await self._owned(session, scope, run_id, lock=True)
            now = await self._now(session)
            if run.lease_until is not None and run.lease_until > now:
                raise RunError("run_busy")
            await session.delete(run)


async def delete_expired_runs(session: AsyncSession, now: datetime, batch_size: int) -> int:
    victims = (
        select(WorkflowRun.id)
        .where(
            WorkflowRun.expires_at <= now,
            (WorkflowRun.lease_until.is_(None) | (WorkflowRun.lease_until <= now)),
        )
        .order_by(WorkflowRun.expires_at, WorkflowRun.id)
        .limit(batch_size)
        .with_for_update(skip_locked=True)
    )
    result = await session.scalars(
        delete(WorkflowRun).where(WorkflowRun.id.in_(victims)).returning(WorkflowRun.id)
    )
    return len(result.all())
