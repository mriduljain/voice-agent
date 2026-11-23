"""Exercise versioned database setup with isolated SQLite databases."""
import os
import subprocess
import sys

import pytest

from app.campaign_store import CampaignStore
import app.vendor_campaigns  # noqa: F401


def run_module(module, uri, *args):
    env = dict(os.environ, CAMPAIGN_DATABASE_URI=uri)
    return subprocess.run([sys.executable, '-m', module, *args], env=env, capture_output=True, text=True)


@pytest.mark.asyncio
async def test_production_requires_migrated_schema(tmp_path):
    uri = f'sqlite+aiosqlite:///{tmp_path / "new.db"}'
    store = CampaignStore(uri)
    with pytest.raises(RuntimeError, match='schema is not at the required migration'):
        await store.initialize(require_migrations=True)
    migration = run_module('alembic', uri, 'upgrade', 'head')
    assert migration.returncode == 0, migration.stderr
    await store.initialize(require_migrations=True)
    await store.close()


@pytest.mark.asyncio
async def test_existing_matching_schema_can_be_adopted(tmp_path):
    uri = f'sqlite+aiosqlite:///{tmp_path / "existing.db"}'
    store = CampaignStore(uri)
    await store.initialize()
    await store.create_campaign('Existing campaign', 'Broker')
    await store.close()
    result = run_module('scripts.adopt_campaign_schema', uri)
    assert result.returncode == 0, result.stderr + result.stdout
    await store.initialize(require_migrations=True)
    await store.close()


@pytest.mark.asyncio
async def test_schema_adoption_rejects_differences(tmp_path):
    import sqlite3
    path = tmp_path / 'incomplete.db'
    with sqlite3.connect(path) as connection:
        connection.execute('CREATE TABLE campaigns (id VARCHAR(36) PRIMARY KEY)')
    uri = f'sqlite+aiosqlite:///{path}'
    result = run_module('scripts.adopt_campaign_schema', uri)
    assert result.returncode != 0
    assert 'no stamp applied' in result.stdout
    with sqlite3.connect(path) as connection:
        assert connection.execute("SELECT count(*) FROM sqlite_master WHERE name = 'alembic_version'").fetchone()[0] == 0


def test_production_requires_explicit_postgresql_uri(monkeypatch):
    from app.campaign_store import build_campaign_store
    monkeypatch.setenv('VOICE_PRODUCTION', 'true')
    monkeypatch.delenv('CAMPAIGN_DATABASE_URI', raising=False)
    with pytest.raises(RuntimeError, match='requires CAMPAIGN_DATABASE_URI'):
        build_campaign_store()
    monkeypatch.setenv('CAMPAIGN_DATABASE_URI', 'sqlite+aiosqlite:////tmp/not-durable.db')
    with pytest.raises(RuntimeError, match='postgresql'):
        build_campaign_store()
    uri = 'postgresql+asyncpg://user:password@db.example/test'
    monkeypatch.setenv('CAMPAIGN_DATABASE_URI', uri)
    assert build_campaign_store().database_uri == uri


def test_cloud_sql_socket_uri_passes_through_asyncpg():
    from sqlalchemy.engine import make_url
    from sqlalchemy.dialects.postgresql.asyncpg import PGDialect_asyncpg
    uri = 'postgresql+asyncpg://user:pass@/voice_campaigns?host=/cloudsql/project:region:instance'
    _, options = PGDialect_asyncpg().create_connect_args(make_url(uri))
    assert options['host'] == '/cloudsql/project:region:instance'
    assert options['database'] == 'voice_campaigns'
