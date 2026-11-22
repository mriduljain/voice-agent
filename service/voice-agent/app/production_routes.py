"""Restrict exposed endpoints when the service runs in production mode."""

import os

from starlette.responses import PlainTextResponse


def is_production() -> bool:
    return os.getenv("VOICE_PRODUCTION", "").lower() in ("1", "true", "yes")


class ProductionRouteGuard:
    """Block development and unverified transport routes in production."""

    def __init__(self, app, enabled: bool = False):
        self.app = app
        self.enabled = enabled

    async def __call__(self, scope, receive, send):
        if not self.enabled or scope['type'] not in ('http', 'websocket'):
            return await self.app(scope, receive, send)
        path = scope.get('path', '')
        allowed = path == '/campaign-ui' or path.startswith('/vendor/') or path in (
            '/telephony/exotel/health', '/telephony/exotel/status',
            '/telephony/exotel/outbound-media',
        )
        if allowed:
            return await self.app(scope, receive, send)
        if scope['type'] == 'websocket':
            await send({'type': 'websocket.close', 'code': 1008})
        else:
            await PlainTextResponse('Not found', status_code=404)(scope, receive, send)
