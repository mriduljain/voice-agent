"""Safe development launcher and carrier-only proxy tests."""
import io
import json
from types import SimpleNamespace

import pytest
from aiohttp import WSMsgType, web
from aiohttp.test_utils import TestClient, TestServer

from scripts.dev_tunnel import auxiliary_process_env, development_env, discover_tunnel, wait_until_ready
from scripts.dev_tunnel_proxy import create_app


def test_development_environment_disables_real_dialing_and_isolates_data():
    previous = {'EXOTEL_ACCOUNT_SID': 'real', 'EXOTEL_API_KEY': 'real', 'EXOTEL_API_TOKEN': 'real',
                'EXOTEL_CALLER_ID': 'real', 'EXOTEL_VERIFIER_MODE': 'cloudflare',
                'EXOTEL_DIRECT_SOURCE_NETWORKS': '192.0.2.0/24',
                'EXOTEL_CLOUDFLARE_ORIGIN_TOKEN': 'real', 'CAMPAIGN_DATABASE_URI': 'production',
                'VOICE_PRODUCTION': 'true', 'CALL_SUMMARY_MODEL': 'real'}
    env = development_env(previous, 'https://temporary-name.trycloudflare.com', '/tmp/test-dev.db', 'test-key-for-local-only')
    assert all(env[key] == '' for key in ('EXOTEL_ACCOUNT_SID', 'EXOTEL_API_KEY', 'EXOTEL_API_TOKEN', 'EXOTEL_CALLER_ID', 'EXOTEL_VERIFIER_MODE', 'EXOTEL_DIRECT_SOURCE_NETWORKS', 'EXOTEL_CLOUDFLARE_ORIGIN_TOKEN', 'CAMPAIGN_DATABASE_URI', 'VOICE_PRODUCTION', 'CALL_SUMMARY_MODEL'))
    assert env['EXOTEL_STREAM_URL'] == 'wss://temporary-name.trycloudflare.com/telephony/exotel/outbound-media'
    assert env['EXOTEL_STATUS_CALLBACK'] == 'https://temporary-name.trycloudflare.com/telephony/exotel/status'
    assert env['CAMPAIGN_DB_PATH'] == '/tmp/test-dev.db'
    assert json.loads(env['VENDOR_API_KEYS']) == {'local-broker': 'test-key-for-local-only'}


def test_auxiliary_processes_do_not_receive_credentials():
    env = auxiliary_process_env({'PATH': '/bin', 'EXOTEL_API_KEY': 'secret', 'GOOGLE_APPLICATION_CREDENTIALS': '/secret', 'GEMINI_API_KEY': 'secret', 'VENDOR_API_KEYS': 'secret', 'VOICE_DEV_BROKER_KEY': 'secret', 'CLOUDFLARE_API_TOKEN': 'secret'})
    assert env == {'PATH': '/bin'}


@pytest.mark.parametrize('url', ['http://name.trycloudflare.com', 'https://name.trycloudflare.com/path', 'https://name.trycloudflare.com.evil.test', 'https://name.trycloudflare.com:443', 'https://user@name.trycloudflare.com'])
def test_development_environment_rejects_non_quick_tunnel_origins(url):
    with pytest.raises(ValueError):
        development_env({}, url, '/tmp/test.db', 'temporary-key')


def test_discover_tunnel_reads_cloudflared_output():
    process = SimpleNamespace(stdout=io.StringIO('starting\n| https://test-name.trycloudflare.com |\n'), poll=lambda: None)
    assert discover_tunnel(process, timeout=1) == 'https://test-name.trycloudflare.com'


def test_readiness_fails_if_process_exits(monkeypatch):
    monkeypatch.setattr('scripts.dev_tunnel.tunnel_healthy', lambda *_: False)
    with pytest.raises(RuntimeError, match='stopped'):
        wait_until_ready('https://test.trycloudflare.com', [SimpleNamespace(poll=lambda: 1)], timeout=1)


@pytest.mark.asyncio
async def test_proxy_limits_routes_and_relays_synthetic_carrier_events():
    upstream = web.Application()
    async def health(request):
        return web.json_response({'status': 'ok'}, headers={'X-Voice-Dev-Instance': 'expected-instance'})
    async def status(request):
        if request.headers.get('x-local-test-token') != 'test-only':
            return web.Response(status=403)
        return web.Response(text=await request.text())
    async def media(request):
        if request.headers.get('x-local-test-token') != 'test-only':
            return web.Response(status=403)
        ws = web.WebSocketResponse()
        await ws.prepare(request)
        async for message in ws:
            if message.type == WSMsgType.TEXT:
                await ws.send_str(message.data)
                break
        return ws
    upstream.router.add_get('/telephony/exotel/health', health)
    upstream.router.add_post('/telephony/exotel/status', status)
    upstream.router.add_get('/telephony/exotel/outbound-media', media)
    async with TestServer(upstream) as origin:
        proxy_app = create_app(str(origin.make_url('/')).rstrip('/'))
        async with TestClient(TestServer(proxy_app)) as client:
            assert (await client.get('/campaign-ui')).status == 404
            assert (await client.get('/vendor/campaigns')).status == 404
            health_response = await client.get('/telephony/exotel/health')
            assert health_response.status == 200
            assert health_response.headers['X-Voice-Dev-Instance'] == 'expected-instance'
            assert (await client.post('/telephony/exotel/status', data='event=answered')).status == 403
            response = await client.post('/telephony/exotel/status', data='event=answered', headers={'x-local-test-token': 'test-only'})
            assert response.status == 200 and await response.text() == 'event=answered'
            async with client.ws_connect('/telephony/exotel/outbound-media', headers={'x-local-test-token': 'test-only'}) as ws:
                await ws.send_json({'event': 'media'})
                assert (await ws.receive_json())['event'] == 'media'


def test_launcher_shuts_down_server_and_proxy_when_tunnel_exits(monkeypatch):
    import scripts.dev_tunnel as launcher
    launched = []
    class FakeProcess:
        def __init__(self, kind):
            self.kind = kind
            self.stopped = False
            self.stdout = io.StringIO('')
        def poll(self):
            return 1 if self.kind == 'tunnel' or self.stopped else None
        def terminate(self):
            self.stopped = True
        def wait(self, timeout):
            return 0
    def popen(args, **kwargs):
        kind = ('proxy', 'tunnel', 'server')[len(launched)]
        process = FakeProcess(kind)
        launched.append((process, args, kwargs))
        return process
    monkeypatch.setattr(launcher.shutil, 'which', lambda _: '/fake/cloudflared')
    monkeypatch.setattr(launcher.subprocess, 'Popen', popen)
    monkeypatch.setattr(launcher, 'discover_tunnel', lambda _: 'https://test.trycloudflare.com')
    monkeypatch.setattr(launcher, 'wait_until_ready', lambda *args, **kwargs: None)
    monkeypatch.setattr(launcher.sys, 'argv', ['dev_tunnel'])
    monkeypatch.setenv('VOICE_DEV_BROKER_KEY', 'local-test-only-key')
    monkeypatch.setenv('EXOTEL_API_KEY', 'real-credential-must-not-be-used')
    assert launcher.main() == 1
    assert launched[0][0].stopped and launched[2][0].stopped
    assert 'EXOTEL_API_KEY' not in launched[0][2]['env']
    assert 'EXOTEL_API_KEY' not in launched[1][2]['env']
    assert launched[2][2]['env']['EXOTEL_API_KEY'] == ''


def test_readiness_allows_transient_dns_failure(monkeypatch):
    checks = iter([False, False, True])
    monkeypatch.setattr('scripts.dev_tunnel.tunnel_healthy', lambda *_: next(checks))
    monkeypatch.setattr('scripts.dev_tunnel.time.sleep', lambda _: None)
    wait_until_ready('https://test.trycloudflare.com', [SimpleNamespace(poll=lambda: None)], timeout=2)


def test_health_probe_rejects_an_unrelated_process(monkeypatch):
    import scripts.dev_tunnel as launcher
    class Response:
        status = 200
        headers = {'X-Voice-Dev-Instance': 'different-instance'}
        def __enter__(self):
            return self
        def __exit__(self, *args):
            pass
    monkeypatch.setattr(launcher, 'urlopen', lambda *args, **kwargs: Response())
    assert not launcher.tunnel_healthy('http://127.0.0.1:18090', 'expected-instance')
    assert launcher.tunnel_healthy('http://127.0.0.1:18090', 'different-instance')
