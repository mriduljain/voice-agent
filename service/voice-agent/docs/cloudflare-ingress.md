# Cloudflare ingress for Exotel: staging design

This is a proposed configuration, not an active or verified deployment. The application verifier is one layer; a token or an IP header alone is not proof that Exotel sent a request. Do not enable seller calls until every boundary below is configured and tested for the actual account.

## Required boundaries

1. Use a dedicated, proxied Cloudflare hostname for the Exotel callback and media endpoints. Configure a named tunnel or another authenticated, private path to the origin. Do not expose an origin route that bypasses the edge controls. If the origin is Cloud Run, ensure the actual network path, ingress settings and authentication prevent direct access to its `run.app` URL and other bypasses; a tunnel by itself does not make a Cloud Run origin private. Keep the broker UI/API on a separate hostname.
2. Obtain the current callback and WebSocket source ranges directly from Exotel for this account. Configure separate Cloudflare WAF rules for the exact carrier endpoints and their respective source ranges, and block all other traffic to the carrier hostname. Do not use an IP Access rule that bypasses other WAF rules. Ensure unknown paths, alternate encodings, methods and other hostnames cannot reach these endpoints through another route. WAF IP checks are not cryptographic carrier authentication.
3. On the carrier hostname, configure a Cloudflare request-header transform to **set/overwrite** `x-voice-origin-token` with a high-entropy secret known only to the origin and authorized Cloudflare administrators. Generate at least 32 random bytes and encode them as URL-safe text. Do not commit it, log it, put it in a URL or send it to browser clients. Limit secret access and define rotation before use. Cloudflare settings, API tokens, configuration exports and any Terraform state holding the literal header value must be protected as secrets. The header must not be injected on the broker hostname or any route available to untrusted clients.
4. Configure the application with the same token via a secret manager, and the independently obtained source ranges. The verifier accepts the IP in a single `CF-Connecting-IP` header only after checking the origin token; it ignores `X-Forwarded-For`. Do not permit untrusted Cloudflare Workers, snippets or alternate proxy paths that can supply or alter the trusted headers or bypass WAF. Check that other transforms and Pseudo IPv4 settings preserve the expected client IP. Verify these assumptions for both HTTP callbacks and WebSocket handshakes.
5. The tested quick tunnel and its changing hostname are not a substitute for the named, policy-controlled setup. Do not configure the direct-peer verifier behind Cloudflare or Cloud Run.

## Carrier information still to verify

The broker supplied `115.249.28.0/26`, `183.82.96.0/24`, and `3.108.0.0/16` as candidate callback and media ranges. They have **not** been verified against current account-specific Exotel documentation and are not defaults. The `/16` includes a broad shared cloud range; IP matching does not prove an individual request came from Exotel. Obtain confirmation from Exotel for the specific Voice AI callback and WebSocket products before use.

The broker also reported optional HMAC signatures and HTTP Basic authentication for status callbacks. The public Voice AI callback documentation reviewed for this implementation did not specify a signature header, algorithm, signed bytes, key provisioning or replay protection for this endpoint. The Basic Auth in the public Connect Voice AI documentation describes requests **to** Exotel; do not assume it authenticates incoming callbacks. Ask Exotel for the account-specific inbound contract. **HMAC and inbound Basic Auth are not implemented** and this origin-token verifier does not provide carrier payload authentication. Keep dispatch disabled until the applicable carrier authentication and edge controls are confirmed and implemented.

Configuration names (values must be supplied securely; do not copy example addresses as real carrier ranges):

```text
EXOTEL_VERIFIER_MODE=cloudflare
EXOTEL_CLOUDFLARE_ORIGIN_TOKEN=<secret from secret manager>
EXOTEL_CALLBACK_SOURCE_NETWORKS=<comma-separated callback CIDRs>
EXOTEL_STREAM_SOURCE_NETWORKS=<comma-separated media CIDRs>
```

All four values are required. Empty, invalid or unrestricted (`/0`) ranges, short tokens and conflicting direct-source configuration fail startup. Exotel callback and media traffic remain denied when no verifier is configured. The app does not inspect Cloudflare configuration or confirm that WAF/origin isolation is active; an operator must verify those controls before enabling dispatch.

## Staging verification without a telephone call

- Use a separate staging hostname, secret, database and test-only source ranges. Avoid configuring real Exotel dialing credentials.
- From a source outside the staging allowlist, verify Cloudflare blocks callback HTTP and WebSocket upgrade requests. Spoofed `CF-Connecting-IP`, `X-Forwarded-For` and origin-token headers must not bypass the edge rule.
- From a temporarily permitted staging source, send simulated callback and WebSocket events through Cloudflare and verify correlation with a test call record. Verify missing, incorrect or duplicated origin and IP headers are rejected at the origin. Remove temporary source ranges after testing.
- Test direct-origin access with and without forged headers; it must be unreachable or denied. Check that the token is never returned to clients and is not exposed through logs. Verify WAF behavior and header transformation on the WebSocket handshake as well as ordinary HTTP.
- Confirm that the actual Exotel callback and stream ranges are current before carrier integration. These checks do not validate the real Exotel network path or replace an explicitly authorized team-controlled test call later.

References: [Cloudflare request header transforms](https://developers.cloudflare.com/rules/transform/request-header-modification/), [Cloudflare WAF IP access rules](https://developers.cloudflare.com/waf/tools/ip-access-rules/), and [Cloudflare Tunnel origin parameters](https://developers.cloudflare.com/tunnel/reference/origin-parameters/).

## Cloud Run application wiring

The opt-in single-project Terraform variables `enable_cloudflare_exotel_ingress`, `exotel_cloudflare_origin_secret_id`, `exotel_cloudflare_origin_secret_version`, `exotel_callback_source_networks` and `exotel_stream_source_networks` wire the application settings and grant access to an existing Secret Manager secret. The token value is not stored in Terraform. This does **not** configure Cloudflare rules, provide a private origin, validate Exotel's ranges or implement callback HMAC. The flag defaults to false; review and validate all boundaries before considering it.

Exotel references: [webhook security](https://developer.exotel.com/docs/references/authentication), [Connect Voice AI](https://developer.exotel.com/docs/agentstream/connect-voice-ai), and [ExoML event endpoint](https://developer.exotel.com/docs/exoml/event-endpoint) (a different endpoint; do not assume its authentication applies to Voice AI callbacks).

## Quick-tunnel development test (2026-11-21)

An isolated local test server and a newly generated quick-tunnel URL were exercised with synthetic callback and media events. The test verified public health access, rejection of requests without a temporary test-only token, authenticated test callback and WebSocket media correlation, and a stored completed status in a disposable local database. No Exotel API request or real phone call was made. The tunnel, server and test data were removed afterward.

This verifies that a dynamically assigned URL can transport the simulated messages; it does not validate Exotel's source IPs, Cloudflare WAF or header transforms, callback HMAC, a named tunnel, or production origin protection. The temporary token verifier was test-only and is not the production Cloudflare verifier.

The development launcher added later automates quick-tunnel address discovery while keeping outbound dialing and carrier verification disabled. Its proxy and supervision were tested with simulated local services. In the initial end-to-end launcher attempts, Cloudflare returned quick-tunnel hostnames that did not resolve from the execution environment before the startup deadline; the launcher stopped its child processes as designed. A later run with a two-minute readiness window succeeded after a transient DNS delay. It verified public health, blocked public UI access, rejected callback and WebSocket requests without a configured verifier, and confirmed that a locally created synthetic campaign could not dial. The test processes and database were removed. This is distinct from the earlier manually orchestrated synthetic quick-tunnel test above.
