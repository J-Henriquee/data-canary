"""Ambiente de migrações Alembic para o banco interno canary-db."""

from logging.config import fileConfig

from alembic import context

from canary.config import Settings
from canary.db import create_canary_engine
from canary.models import Base

config = context.config

if config.config_file_name is not None:
    fileConfig(config.config_file_name)

# Metadata dos modelos SQLAlchemy 2.0 do canary-db (usado por --autogenerate)
target_metadata = Base.metadata


def run_migrations_offline() -> None:
    """Executa migrações em modo offline (gera SQL sem abrir conexão)."""
    url = Settings().canary_db_url.get_secret_value()
    context.configure(
        url=url,
        target_metadata=target_metadata,
        literal_binds=True,
        dialect_opts={"paramstyle": "named"},
        compare_type=True,
        compare_server_default=True,
    )

    with context.begin_transaction():
        context.run_migrations()


def run_migrations_online() -> None:
    """Executa migrações em modo online conectando apenas ao canary-db."""
    connectable = create_canary_engine(Settings())
    try:
        with connectable.connect() as connection:
            context.configure(
                connection=connection,
                target_metadata=target_metadata,
                compare_type=True,
                compare_server_default=True,
            )

            with context.begin_transaction():
                context.run_migrations()
    finally:
        connectable.dispose()


if context.is_offline_mode():
    run_migrations_offline()
else:
    run_migrations_online()
