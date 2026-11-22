from fastapi import FastAPI, WebSocket
from fastapi.testclient import TestClient
from starlette.websockets import WebSocketDisconnect
import pytest

from app.production_routes import ProductionRouteGuard


def test_production_route_guard():
    app = FastAPI()
    app.add_middleware(ProductionRouteGuard, enabled=True)
    @app.get('/vendor/campaigns')
    async def campaigns():
        return {'ok': True}
    @app.get('/apps')
    async def development():
        return {'ok': True}
    @app.websocket('/telephony/exotel/media')
    async def media(ws: WebSocket):
        await ws.accept()
    with TestClient(app) as client:
        assert client.get('/vendor/campaigns').status_code == 200
        assert client.get('/apps').status_code == 404
        with pytest.raises(WebSocketDisconnect):
            with client.websocket_connect('/telephony/exotel/media'):
                pass
