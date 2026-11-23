# Copyright 2026 Google LLC
#
# Licensed under the Apache License, Version 2.0 (the "License");
# you may not use this file except in compliance with the License.
# You may obtain a copy of the License at
#
#     https://www.apache.org/licenses/LICENSE-2.0
#
# Unless required by applicable law or agreed to in writing, software
# distributed under the License is distributed on an "AS IS" BASIS,
# WITHOUT WARRANTIES OR CONDITIONS OF ANY KIND, either express or implied.
# See the License for the specific language governing permissions and
# limitations under the License.

import contextlib
import asyncio

import aiohttp
import os
from collections.abc import AsyncIterator

from a2a.server.tasks import InMemoryTaskStore
from dotenv import load_dotenv
from fastapi import FastAPI
from google.adk.cli.fast_api import get_fast_api_app
from google.adk.runners import Runner

from app.app_utils import services
from app.app_utils.a2a import attach_a2a_routes
from app.vendor_campaigns import router as vendor_router
from app.campaign_worker import worker
from app.exotel_client import ExotelClient, ExotelConfig
from app.outbound_calls import OutboundCallService
from app.exotel_verification import configured_verifiers
from app.production_routes import ProductionRouteGuard, is_production
from fastapi.responses import FileResponse
from app.campaign_store import build_campaign_store
from app.exotel_adapter import router as exotel_router


load_dotenv()
allow_origins = (
    os.getenv("ALLOW_ORIGINS", "").split(",") if os.getenv("ALLOW_ORIGINS") else None
)
otel_to_cloud = os.getenv("OTEL_TO_CLOUD", "false").lower() in (
    "1",
    "true",
    "yes",
)

AGENT_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


@contextlib.asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncIterator[None]:
    # Reject partial verifier configuration before opening sessions or database pools.
    callback_verifier, stream_verifier = configured_verifiers(os.environ)
    app.state.dev_instance_id = os.getenv("VOICE_DEV_INSTANCE_ID", "")
    from app.agent import app as adk_app
    from app.agent import root_agent

    runner = Runner(
        app=adk_app,
        session_service=services.get_session_service(),
        artifact_service=services.get_artifact_service(),
        auto_create_session=True,
    )
    app.state.runner = runner
    app.state.agent_app_name = adk_app.name

    campaign_store = build_campaign_store()
    await campaign_store.initialize(require_migrations=is_production())
    app.state.campaign_store = campaign_store
    await attach_a2a_routes(
        app,
        agent=root_agent,
        runner=runner,
        task_store=InMemoryTaskStore(),
        rpc_path=f"/a2a/{adk_app.name}",
    )
    http_session = aiohttp.ClientSession()
    required = ["EXOTEL_ACCOUNT_SID", "EXOTEL_API_KEY", "EXOTEL_API_TOKEN", "EXOTEL_CALLER_ID", "EXOTEL_STREAM_URL", "EXOTEL_STATUS_CALLBACK"]
    if all(os.getenv(key) for key in required):
        config = ExotelConfig(account_sid=os.environ[required[0]], api_key=os.environ[required[1]], api_token=os.environ[required[2]], caller_id=os.environ[required[3]], stream_url=os.environ[required[4]], status_callback=os.environ[required[5]], api_base_url=os.getenv("EXOTEL_API_BASE_URL") or os.getenv("EXOTEL_BASE_URL") or "https://api.in.exotel.com")
        app.state.outbound_call_service = OutboundCallService(campaign_store, ExotelClient(config, http_session))
    if callback_verifier and stream_verifier:
        app.state.exotel_callback_verifier = callback_verifier
        app.state.exotel_stream_verifier = stream_verifier
    task = asyncio.create_task(worker(app))
    try:
        yield
    finally:
        task.cancel()
        with contextlib.suppress(asyncio.CancelledError):
            await task
        await http_session.close()
        await campaign_store.close()


app: FastAPI = get_fast_api_app(
    agents_dir=AGENT_DIR,
    web=True,
    artifact_service_uri=services.ARTIFACT_SERVICE_URI,
    allow_origins=allow_origins,
    session_service_uri=services.SESSION_SERVICE_URI,
    otel_to_cloud=otel_to_cloud,
    lifespan=lifespan,
)
app.add_middleware(ProductionRouteGuard, enabled=is_production())
app.title = "voice-agent"
app.description = "API for interacting with the Agent voice-agent"
# register the our Exotel router's endpoints with our FastAPI application.
app.include_router(exotel_router)
app.include_router(vendor_router)


@app.get("/campaign-ui", include_in_schema=False)
async def campaign_ui():
    return FileResponse(os.path.join(AGENT_DIR, "app", "campaign_ui.html"))


# Main execution
if __name__ == "__main__":
    import uvicorn

    uvicorn.run(app, host="0.0.0.0", port=8000)
