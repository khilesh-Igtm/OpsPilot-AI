import asyncio
from argparse import ArgumentParser
from datetime import UTC, datetime, timedelta

from pydantic import ValidationError
from sqlalchemy.exc import SQLAlchemyError

from app.core.logging import configure_logging
from app.core.settings import Settings
from app.db.database import Database, create_database
from app.repositories.activity import clean_activity
from app.repositories.approvals import clean_approvals
from app.repositories.runs import delete_expired_runs
from app.repositories.session_cleanup import delete_abandoned_flows, delete_stale_sessions
from app.repositories.workspace import delete_expired_consents

MAX_BATCH_SIZE = 1000


async def cleanup(
    database: Database, settings: Settings, *, now: datetime, batch_size: int
) -> tuple[int, int]:
    if not 1 <= batch_size <= MAX_BATCH_SIZE:
        raise ValueError("Cleanup batch size must be between 1 and 1000.")
    cutoff = now - timedelta(seconds=settings.session_retention_seconds)
    idle = timedelta(seconds=settings.session_idle_timeout_seconds)
    async with asyncio.timeout(30), database.sessions.begin() as session:
        sessions = await delete_stale_sessions(session, cutoff, idle, batch_size)
        flows = await delete_abandoned_flows(session, now, batch_size)
    return sessions, flows


async def run_cleanup(
    batch_size: int, *, runs: bool = False, workspace: bool = False, approvals: bool = False
) -> None:
    settings = Settings()
    logger = configure_logging(settings.log_level)
    database = create_database(settings)
    if database is None:
        raise SystemExit("Session cleanup requires a configured database.")

    try:
        if runs or workspace or approvals:
            async with asyncio.timeout(30), database.sessions.begin() as session:
                now = datetime.now(UTC)
                if runs:
                    deleted = await delete_expired_runs(session, now, batch_size)
                elif approvals:
                    deleted = await clean_approvals(session, now, batch_size)
                    await clean_activity(session, now, batch_size)
                else:
                    deleted = await delete_expired_consents(session, now, batch_size)
            if runs:
                logger.info("run_cleanup", extra={"runs_deleted": deleted})
            elif approvals:
                logger.info("approval_cleanup")
            else:
                logger.info("workspace_consent_cleanup", extra={"consents_deleted": deleted})
            return
        sessions, flows = await cleanup(
            database, settings, now=datetime.now(UTC), batch_size=batch_size
        )
    finally:
        await database.engine.dispose()
    logger.info(
        "session_cleanup",
        extra={"sessions_deleted": sessions, "oauth_transactions_deleted": flows},
    )


def main() -> None:
    parser = ArgumentParser(description="Delete one bounded batch of expired records.")
    parser.add_argument("--batch-size", type=int, default=250)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--runs", action="store_true", help="Clean expired workflow run records.")
    mode.add_argument("--workspace", action="store_true", help="Clean expired Workspace consent.")
    mode.add_argument(
        "--approvals",
        action="store_true",
        help="Expire approvals and purge old audit and Workspace activity rows.",
    )
    arguments = parser.parse_args()
    if not 1 <= arguments.batch_size <= MAX_BATCH_SIZE:
        parser.error("batch size must be between 1 and 1000")
    try:
        asyncio.run(
            run_cleanup(
                arguments.batch_size,
                runs=arguments.runs,
                workspace=arguments.workspace,
                approvals=arguments.approvals,
            )
        )
    except (SQLAlchemyError, TimeoutError, ValidationError):
        raise SystemExit("Cleanup failed. Check database readiness and configuration.") from None


if __name__ == "__main__":
    main()
