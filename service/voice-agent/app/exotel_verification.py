"""Source checks for a direct, non-proxied Exotel connection.

For Cloudflare Tunnel the network peer is cloudflared, not Exotel; do not use
this verifier there. Enforce provider source ranges at a trusted ingress.
"""

from ipaddress import ip_address, ip_network


class DirectSourceVerifier:
    """Allow configured source networks using only the socket peer address.

    The server must be configured not to rewrite ASGI client addresses from
    forwarded headers, and no reverse proxy may sit between Exotel and it.
    Network allowlisting is not cryptographic authentication.
    """

    def __init__(self, networks: list[str]) -> None:
        if not networks:
            raise ValueError("At least one source network is required")
        self.networks = tuple(ip_network(value, strict=True) for value in networks)
        if any(network.prefixlen == 0 for network in self.networks):
            raise ValueError("An unrestricted source network is not allowed")

    async def __call__(self, connection) -> bool:
        peer = connection.scope.get("client")
        if not peer or not isinstance(peer[0], str):
            return False
        try:
            address = ip_address(peer[0])
        except ValueError:
            return False
        return any(address in network for network in self.networks)


class CloudflareOriginVerifier:
    """Check an edge-injected secret and the visitor IP from a trusted proxy.

    This is safe only when the origin token is secret, Cloudflare overwrites it,
    and carrier access is restricted at the edge with no bypass. It does not
    independently prove that Cloudflare or Exotel sent the request.
    """

    def __init__(self, token: str, networks: list[str]) -> None:
        import re
        if not isinstance(token, str) or not re.fullmatch(r'[A-Za-z0-9_-]{32,256}', token):
            raise ValueError('Origin token must contain 32–256 URL-safe characters')
        self._token = token.encode('ascii')
        self._source = DirectSourceVerifier(networks)

    async def __call__(self, connection) -> bool:
        import hmac
        tokens = connection.headers.getlist('x-voice-origin-token')
        addresses = connection.headers.getlist('cf-connecting-ip')
        if len(tokens) != 1 or len(addresses) != 1:
            return False
        try:
            candidate = tokens[0].encode('ascii')
        except (UnicodeEncodeError, AttributeError):
            return False
        if not hmac.compare_digest(self._token, candidate):
            return False
        # Only interpret CF-Connecting-IP after the origin token is verified.
        from types import SimpleNamespace
        return await self._source(SimpleNamespace(scope={'client': (addresses[0], 0)}))


def configured_verifiers(environ):
    """Return callback and media verifiers, or fail closed when unconfigured."""
    mode = environ.get('EXOTEL_VERIFIER_MODE', '')
    direct = environ.get('EXOTEL_DIRECT_SOURCE_NETWORKS', '')
    edge_keys = ('EXOTEL_CLOUDFLARE_ORIGIN_TOKEN', 'EXOTEL_CALLBACK_SOURCE_NETWORKS', 'EXOTEL_STREAM_SOURCE_NETWORKS')
    if mode == 'cloudflare':
        if direct:
            raise ValueError('Direct and Cloudflare verification cannot be combined')
        token = environ.get(edge_keys[0], '')
        callback_networks = [value.strip() for value in environ.get(edge_keys[1], '').split(',') if value.strip()]
        stream_networks = [value.strip() for value in environ.get(edge_keys[2], '').split(',') if value.strip()]
        return CloudflareOriginVerifier(token, callback_networks), CloudflareOriginVerifier(token, stream_networks)
    if mode not in ('', 'direct'):
        raise ValueError('Unknown Exotel verifier mode')
    if any(environ.get(key) for key in edge_keys):
        raise ValueError('Cloudflare verifier configuration requires cloudflare mode')
    if direct:
        if environ.get('K_SERVICE'):
            raise ValueError('Direct source verification is not supported on Cloud Run')
        verifier = DirectSourceVerifier([value.strip() for value in direct.split(',') if value.strip()])
        return verifier, verifier
    if mode == 'direct':
        raise ValueError('Direct source networks are required')
    return None, None
