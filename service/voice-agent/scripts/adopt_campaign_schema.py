"""Stamp an existing database only after its schema matches the baseline.

Back up the database first. Set CAMPAIGN_DATABASE_URI to the target database.
"""
import asyncio
import os

from alembic import command
from alembic.autogenerate import compare_metadata
from alembic.config import Config
from alembic.migration import MigrationContext
from sqlalchemy.ext.asyncio import create_async_engine

from app.campaign_store import Base
import app.call_summaries  # noqa: F401
import app.vendor_campaigns  # noqa: F401


async def check(uri):
    engine = create_async_engine(uri)
    try:
        async with engine.connect() as connection:
            return await connection.run_sync(
                lambda conn: compare_metadata(MigrationContext.configure(conn, opts={'compare_type': True}), Base.metadata)
            )
    finally:
        await engine.dispose()


def main():
    uri = os.getenv('CAMPAIGN_DATABASE_URI')
    if not uri:
        raise SystemExit('Set CAMPAIGN_DATABASE_URI to the existing database')
    differences = asyncio.run(check(uri))
    if differences:
        print('Schema differs from the migration baseline; no stamp applied:')
        for difference in differences:
            print(difference)
        raise SystemExit(1)
    command.stamp(Config('alembic.ini'), 'head')
    print('Existing matching schema stamped at migration head.')


if __name__ == '__main__':
    main()
