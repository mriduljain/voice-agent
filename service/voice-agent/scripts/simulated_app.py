"""Run the real local application with a fake outbound call service only."""
from __future__ import annotations

import contextlib
import os
import sqlite3
from pathlib import Path

from app.fast_api_app import app
from scripts.simulated_carrier import SimulatedOutboundCallService
from app.production_routes import ProductionRouteGuard

# The simulator is local-only and must not expose ADK development transports.
app.add_middleware(ProductionRouteGuard, enabled=True)
_original_lifespan = app.router.lifespan_context


def ensure_simulation_database(path: str) -> None:
    """Prevent accidental use of an existing non-simulation SQLite database."""
    if not path or path == ':memory:':
        raise RuntimeError('Simulation requires a dedicated SQLite database file')
    resolved = Path(path)
    if not resolved.is_absolute():
        resolved = Path(__file__).resolve().parent.parent / resolved
    existed = resolved.exists() and resolved.stat().st_size > 0
    resolved.parent.mkdir(parents=True, exist_ok=True)
    with sqlite3.connect(resolved) as database:
        marker = database.execute("SELECT name FROM sqlite_master WHERE type='table' AND name='simulation_database_marker'").fetchone()
        if existed and not marker:
            raise RuntimeError('Refusing to use an existing non-simulation database')
        if not marker:
            database.execute('CREATE TABLE simulation_database_marker (version INTEGER NOT NULL)')
            database.execute('INSERT INTO simulation_database_marker (version) VALUES (1)')


def validate_simulation_environment():
    if os.getenv('VOICE_DEV_SIMULATION') != '1':
        raise RuntimeError('Simulation requires VOICE_DEV_SIMULATION=1')
    if os.getenv('VOICE_PRODUCTION', '').lower() in ('1', 'true', 'yes') or os.getenv('K_SERVICE'):
        raise RuntimeError('Simulation cannot run in production or Cloud Run')
    if os.getenv('CAMPAIGN_DATABASE_URI'):
        raise RuntimeError('Simulation does not accept a shared database URI')
    if any(os.getenv(key) for key in ('EXOTEL_ACCOUNT_SID', 'EXOTEL_API_KEY', 'EXOTEL_API_TOKEN', 'EXOTEL_CALLER_ID', 'EXOTEL_VERIFIER_MODE', 'EXOTEL_DIRECT_SOURCE_NETWORKS', 'EXOTEL_CLOUDFLARE_ORIGIN_TOKEN', 'EXOTEL_CALLBACK_SOURCE_NETWORKS', 'EXOTEL_STREAM_SOURCE_NETWORKS')):
        raise RuntimeError('Simulation requires carrier credentials and verifiers to be disabled')
    if os.getenv('CALL_SUMMARY_MODEL'):
        raise RuntimeError('Simulation does not use a real summary model')
    ensure_simulation_database(os.getenv('CAMPAIGN_DB_PATH', ''))


@contextlib.asynccontextmanager
async def lifespan(app):
    validate_simulation_environment()
    async with _original_lifespan(app):
        if getattr(app.state, 'outbound_call_service', None):
            raise RuntimeError('A real outbound service must not be configured in simulation')
        app.state.simulation_mode = True
        app.state.outbound_call_service = SimulatedOutboundCallService(app.state.campaign_store)
        # Callable verifiers enable the scheduler but always reject inbound carrier traffic.
        async def reject(_connection):
            return False
        app.state.exotel_callback_verifier = reject
        app.state.exotel_stream_verifier = reject
        try:
            yield
        finally:
            app.state.simulation_mode = False
            app.state.outbound_call_service = None
            app.state.exotel_callback_verifier = None
            app.state.exotel_stream_verifier = None


app.router.lifespan_context = lifespan
