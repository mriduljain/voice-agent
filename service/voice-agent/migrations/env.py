"""Versioned schema migrations for campaign data."""
import asyncio
import os

from alembic import context
from sqlalchemy import pool
from sqlalchemy.ext.asyncio import async_engine_from_config

from app.campaign_store import Base
# Register all tables in the migration metadata.
import app.call_summaries  # noqa: F401
import app.vendor_campaigns  # noqa: F401

config = context.config
target_metadata = Base.metadata


def database_url():
    return os.getenv('CAMPAIGN_DATABASE_URI') or config.get_main_option('sqlalchemy.url')


def run_migrations_offline():
    context.configure(url=database_url(), target_metadata=target_metadata, literal_binds=True, dialect_opts={'paramstyle': 'named'})
    with context.begin_transaction():
        context.run_migrations()


def migrate(connection):
    context.configure(connection=connection, target_metadata=target_metadata, compare_type=True)
    with context.begin_transaction():
        context.run_migrations()


async def run_async_migrations():
    settings = config.get_section(config.config_ini_section) or {}
    settings['sqlalchemy.url'] = database_url()
    engine = async_engine_from_config(settings, prefix='sqlalchemy.', poolclass=pool.NullPool)
    async with engine.connect() as connection:
        await connection.run_sync(migrate)
    await engine.dispose()


def run_migrations_online():
    asyncio.run(run_async_migrations())


if context.is_offline_mode():
    run_migrations_offline()
else:
    run_migrations_online()
