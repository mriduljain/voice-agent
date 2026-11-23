from types import SimpleNamespace

import pytest

from app.exotel_verification import DirectSourceVerifier


@pytest.mark.asyncio
async def test_direct_source_uses_peer_not_forwarded_header():
    verifier = DirectSourceVerifier(["192.0.2.0/24", "2001:db8::/32"])
    assert await verifier(SimpleNamespace(scope={"client": ("192.0.2.10", 123)}, headers={}))
    assert await verifier(SimpleNamespace(scope={"client": ("2001:db8::1", 123)}, headers={}))
    assert not await verifier(SimpleNamespace(scope={"client": ("198.51.100.1", 123)}, headers={"cf-connecting-ip": "192.0.2.10"}))
    assert not await verifier(SimpleNamespace(scope={"client": None}, headers={}))
    assert not await verifier(SimpleNamespace(scope={"client": ("invalid", 123)}, headers={}))


@pytest.mark.parametrize("networks", [[], ["0.0.0.0/0"], ["::/0"], ["not-an-ip"]])
def test_invalid_source_configuration_fails_closed(networks):
    with pytest.raises(ValueError):
        DirectSourceVerifier(networks)


@pytest.mark.asyncio
async def test_cloudflare_verifier_requires_edge_token_and_single_allowed_client_ip():
    from starlette.datastructures import Headers
    from app.exotel_verification import CloudflareOriginVerifier
    token = 'a' * 40
    verifier = CloudflareOriginVerifier(token, ['192.0.2.0/24', '2001:db8::/32'])
    def connection(pairs):
        return SimpleNamespace(headers=Headers(raw=[(k.lower().encode(), v.encode()) for k, v in pairs]), scope={'client': ('127.0.0.1', 123)})
    assert await verifier(connection([('x-voice-origin-token', token), ('cf-connecting-ip', '192.0.2.10')]))
    assert await verifier(connection([('x-voice-origin-token', token), ('cf-connecting-ip', '2001:db8::1')]))
    assert not await verifier(connection([('x-voice-origin-token', 'wrong'), ('cf-connecting-ip', '192.0.2.10')]))
    assert not await verifier(connection([('x-voice-origin-token', token), ('cf-connecting-ip', '198.51.100.1'), ('x-forwarded-for', '192.0.2.10')]))
    assert not await verifier(connection([('x-voice-origin-token', token), ('cf-connecting-ip', '192.0.2.10'), ('cf-connecting-ip', '192.0.2.11')]))
    assert not await verifier(connection([('x-voice-origin-token', token), ('x-voice-origin-token', token), ('cf-connecting-ip', '192.0.2.10')]))
    assert not await verifier(connection([('x-voice-origin-token', token), ('cf-connecting-ip', '192.0.2.10,198.51.100.1')]))
    assert not await verifier(connection([('cf-connecting-ip', '192.0.2.10')]))


def test_carrier_verifier_configuration_fails_closed():
    from app.exotel_verification import configured_verifiers
    assert configured_verifiers({}) == (None, None)
    with pytest.raises(ValueError):
        configured_verifiers({'EXOTEL_VERIFIER_MODE': 'cloudflare'})
    with pytest.raises(ValueError):
        configured_verifiers({'EXOTEL_CLOUDFLARE_ORIGIN_TOKEN': 'a'*40})
    with pytest.raises(ValueError):
        configured_verifiers({'EXOTEL_DIRECT_SOURCE_NETWORKS': '192.0.2.0/24', 'K_SERVICE': 'cloud-run'})
    with pytest.raises(ValueError):
        configured_verifiers({'EXOTEL_VERIFIER_MODE': 'cloudflare', 'EXOTEL_CLOUDFLARE_ORIGIN_TOKEN': 'a'*40, 'EXOTEL_CALLBACK_SOURCE_NETWORKS': '0.0.0.0/0', 'EXOTEL_STREAM_SOURCE_NETWORKS': '192.0.2.0/24'})
    callbacks, streams = configured_verifiers({'EXOTEL_VERIFIER_MODE': 'cloudflare', 'EXOTEL_CLOUDFLARE_ORIGIN_TOKEN': 'a'*40, 'EXOTEL_CALLBACK_SOURCE_NETWORKS': '192.0.2.0/24', 'EXOTEL_STREAM_SOURCE_NETWORKS': '198.51.100.0/24'})
    assert callbacks is not streams
