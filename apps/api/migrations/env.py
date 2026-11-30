from alembic import context
from alembic.util import CommandError
from sqlalchemy import create_engine, pool
from sqlalchemy.exc import SQLAlchemyError

from app.core.settings import Settings
from app.models import User

target_metadata = User.metadata


def run_migrations() -> None:
    if context.is_offline_mode():
        context.configure(
            dialect_name="postgresql", target_metadata=target_metadata, literal_binds=True
        )
        with context.begin_transaction():
            context.run_migrations()
        return

    settings = Settings()
    url = settings.postgres_url()
    if url is None:
        raise CommandError("Set OPSPILOT_DATABASE_URL before running migrations.")

    engine = create_engine(
        url,
        poolclass=pool.NullPool,
        connect_args={"connect_timeout": settings.db_connect_timeout_seconds},
        hide_parameters=True,
    )
    try:
        with engine.connect() as connection:
            context.configure(
                connection=connection, target_metadata=target_metadata, compare_server_default=True
            )
            with context.begin_transaction():
                context.run_migrations()
    except SQLAlchemyError as error:
        raise CommandError(f"Database migration failed ({type(error).__name__}).") from None
    finally:
        engine.dispose()


run_migrations()
