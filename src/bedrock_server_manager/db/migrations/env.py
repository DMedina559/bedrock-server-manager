from logging.config import fileConfig

from alembic import context
from sqlalchemy import engine_from_config, pool

from bedrock_server_manager.config import bcm_config

# add your model's MetaData object here
# for 'autogenerate' support
from bedrock_server_manager.db.models import Base

# this is the Alembic Config object, which provides
# access to the values within the .ini file in use.
config = context.config

# Interpret the config file for Python logging.
# This line sets up loggers basically.
# Only configure logging when not running from a test context
if config.get_main_option("skip_logging_config", "false").lower() != "true":
    if config.config_file_name is not None:
        fileConfig(config.config_file_name)

# from myapp import mymodel
# target_metadata = mymodel.Base.metadata
target_metadata = Base.metadata

# other values from the config, defined by the needs of env.py,
# can be acquired:
# my_important_option = config.get_main_option("my_important_option")
# ... etc.


def get_database_url():
    configured = config.get_main_option("sqlalchemy.url")
    url = (
        configured
        if configured and configured != "driver://user:pass@localhost/dbname"
        else bcm_config.load_config().get("db_url")
    )
    if url:
        from bedrock_server_manager.db.database import Database

        return Database(url)._get_sync_db_url()
    return configured


def run_migrations_offline() -> None:
    """Run migrations in 'offline' mode."""
    url = get_database_url()
    context.configure(
        url=url,
        target_metadata=target_metadata,
        literal_binds=True,
        dialect_opts={"paramstyle": "named"},
    )

    with context.begin_transaction():
        context.run_migrations()


def run_migrations_online() -> None:
    """Run migrations in 'online' mode.

    In this scenario we need to create an Engine
    and associate a connection with the context.

    """
    # This line allows for an external connection to be passed in
    connectable = config.attributes.get("connection", None)

    if connectable is None:
        # If no connection is passed, create one from the config
        configuration = config.get_section(config.config_ini_section)
        if configuration is None:
            raise RuntimeError("Alembic config section not found")
        configuration["sqlalchemy.url"] = get_database_url()
        connectable = engine_from_config(
            configuration,
            prefix="sqlalchemy.",
            poolclass=pool.NullPool,
        )

    if hasattr(connectable, "connect"):
        with connectable.connect() as connection:
            context.configure(connection=connection, target_metadata=target_metadata)  # type: ignore
            with context.begin_transaction():
                context.run_migrations()
    else:
        context.configure(connection=connectable, target_metadata=target_metadata)  # type: ignore
        with context.begin_transaction():
            context.run_migrations()


if context.is_offline_mode():
    run_migrations_offline()
else:
    run_migrations_online()
