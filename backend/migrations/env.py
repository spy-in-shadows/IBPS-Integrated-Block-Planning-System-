"""Alembic environment for IBPS.

Two ways in:
- ``alembic upgrade head`` from backend/: connects to ``DATABASE_URL``.
- ``app.db.store.run_migrations``: passes an open connection in
  ``config.attributes["connection"]`` (used at API startup and in tests).
"""

from alembic import context

# ``app`` is importable after ``pip install -e backend`` (alembic.ini's prepend_sys_path
# also covers running ``alembic`` from backend/ without installing).
import app.config  # noqa: F401  (loads .env, like the API, so DATABASE_URL matches)
from app.db.config import database_url
from app.db.models import Base

target_metadata = Base.metadata

# Only the alembic CLI has an ini file; the API passes a connection and keeps its logging.
if context.config.config_file_name and "connection" not in context.config.attributes:
    from logging.config import fileConfig

    fileConfig(context.config.config_file_name, disable_existing_loggers=False)


def _configure_and_run(connection) -> None:
    context.configure(
        connection=connection,
        target_metadata=target_metadata,
        render_as_batch=connection.dialect.name == "sqlite",
    )
    with context.begin_transaction():
        context.run_migrations()


def run_migrations_offline() -> None:
    context.configure(
        url=database_url(),
        target_metadata=target_metadata,
        literal_binds=True,
        dialect_opts={"paramstyle": "named"},
    )
    with context.begin_transaction():
        context.run_migrations()


def run_migrations_online() -> None:
    connection = context.config.attributes.get("connection")
    if connection is not None:
        _configure_and_run(connection)
        return
    from app.db.store import create_db_engine

    engine = create_db_engine(database_url())
    try:
        with engine.connect() as conn:
            _configure_and_run(conn)
            conn.commit()
    finally:
        engine.dispose()


if context.is_offline_mode():
    run_migrations_offline()
else:
    run_migrations_online()
