"""Loopback proxy exposing only the development carrier endpoints."""
from __future__ import annotations

import argparse
import asyncio
from contextlib import suppress

from aiohttp import ClientSession, WSMsgType, WSServerHandshakeError, web

_ALLOWED_HEADERS = {'content-type', 'x-local-test-token'}
_CLIENT = web.AppKey('client', ClientSession)


def create_app(target: str) -> web.Application:
    app = web.Application(client_max_size=65536)

    async def startup(app):
        app[_CLIENT] = ClientSession()

    async def cleanup(app):
        await app[_CLIENT].close()

    def headers(request):
        return {key: value for key, value in request.headers.items() if key.lower() in _ALLOWED_HEADERS}

    async def status(request):
        try:
            async with app[_CLIENT].post(target + '/telephony/exotel/status', data=await request.read(), headers=headers(request), allow_redirects=False) as response:
                return web.Response(status=response.status, body=await response.read(), content_type=response.content_type)
        except Exception:
            return web.Response(status=503, text='Local app unavailable')

    async def health(request):
        try:
            async with app[_CLIENT].get(target + '/telephony/exotel/health', allow_redirects=False) as response:
                instance = response.headers.get('X-Voice-Dev-Instance')
                extra_headers = {'X-Voice-Dev-Instance': instance} if instance else {}
                return web.Response(status=response.status, body=await response.read(), content_type=response.content_type, headers=extra_headers)
        except Exception:
            return web.Response(status=503, text='Local app unavailable')

    async def media(request):
        upstream_url = target.replace('http://', 'ws://', 1) + '/telephony/exotel/outbound-media'
        if request.query_string:
            upstream_url += '?' + request.query_string
        try:
            upstream = await app[_CLIENT].ws_connect(upstream_url, headers=headers(request), max_msg_size=1_000_000)
        except WSServerHandshakeError as exc:
            return web.Response(status=exc.status)
        except Exception:
            return web.Response(status=503, text='Local app unavailable')
        downstream = web.WebSocketResponse(max_msg_size=1_000_000)
        try:
            await downstream.prepare(request)
            async def relay(source, destination):
                async for message in source:
                    if message.type == WSMsgType.TEXT:
                        await destination.send_str(message.data)
                    elif message.type == WSMsgType.BINARY:
                        await destination.send_bytes(message.data)
                    elif message.type in (WSMsgType.CLOSE, WSMsgType.CLOSED, WSMsgType.ERROR):
                        break
            tasks = [asyncio.create_task(relay(downstream, upstream)), asyncio.create_task(relay(upstream, downstream))]
            done, pending = await asyncio.wait(tasks, return_when=asyncio.FIRST_COMPLETED)
            for task in pending:
                task.cancel()
            await asyncio.gather(*done, *pending, return_exceptions=True)
        finally:
            with suppress(Exception):
                await upstream.close()
            with suppress(Exception):
                await downstream.close()
        return downstream

    app.on_startup.append(startup)
    app.on_cleanup.append(cleanup)
    app.router.add_get('/telephony/exotel/health', health)
    app.router.add_post('/telephony/exotel/status', status)
    app.router.add_get('/telephony/exotel/outbound-media', media)
    return app


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--port', type=int, required=True)
    parser.add_argument('--target-port', type=int, required=True)
    args = parser.parse_args()
    web.run_app(create_app(f'http://127.0.0.1:{args.target_port}'), host='127.0.0.1', port=args.port, access_log=None, print=None)


if __name__ == '__main__':
    main()
