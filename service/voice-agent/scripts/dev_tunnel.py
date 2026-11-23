"""Start a development quick tunnel with outbound calling disabled.

This launcher is intentionally not a carrier-authentication mechanism.
"""
from __future__ import annotations

import argparse
import json
import os
import queue
import re
import secrets
import signal
import shutil
import subprocess
import sys
import threading
import time
from urllib.parse import urlsplit
from urllib.request import urlopen
from contextlib import suppress

URL_PATTERN = re.compile(r'https://[a-z0-9-]+\.trycloudflare\.com')


def development_env(base, tunnel_url: str, database_path: str, broker_key: str):
    url = urlsplit(tunnel_url)
    if url.scheme != 'https' or not url.hostname or not re.fullmatch(r'[a-z0-9-]+\.trycloudflare\.com', url.hostname) or url.path or url.query or url.fragment or url.username or url.password or url.port:
        raise ValueError('Expected a Cloudflare quick-tunnel HTTPS origin')
    env = dict(base)
    for key in list(env):
        if key.startswith('EXOTEL_'):
            env[key] = ''
    # Empty values override .env and prevent real dialing or test-verifier bypass.
    for key in ('EXOTEL_ACCOUNT_SID', 'EXOTEL_API_KEY', 'EXOTEL_API_TOKEN', 'EXOTEL_CALLER_ID',
                'EXOTEL_VERIFIER_MODE', 'EXOTEL_DIRECT_SOURCE_NETWORKS', 'EXOTEL_CLOUDFLARE_ORIGIN_TOKEN',
                'EXOTEL_CALLBACK_SOURCE_NETWORKS', 'EXOTEL_STREAM_SOURCE_NETWORKS', 'EXOTEL_BASE_URL', 'EXOTEL_API_BASE_URL'):
        env[key] = ''
    env.update({
        'EXOTEL_STREAM_URL': f'wss://{url.hostname}/telephony/exotel/outbound-media',
        'EXOTEL_STATUS_CALLBACK': f'https://{url.hostname}/telephony/exotel/status',
        'CAMPAIGN_DATABASE_URI': '', 'CAMPAIGN_DB_PATH': database_path,
        'VOICE_PRODUCTION': '', 'GOOGLE_SIGNIN_CLIENT_ID': '', 'VENDOR_GOOGLE_USERS': '',
        'VENDOR_API_KEYS': json.dumps({'local-broker': broker_key}),
        'CALL_SUMMARY_MODEL': '', 'OTEL_TO_CLOUD': 'false',
        'VOICE_DEV_INSTANCE_ID': secrets.token_urlsafe(24),
    })
    return env


def simulation_env(base, database_path: str, broker_key: str):
    env = development_env(base, 'https://simulation.trycloudflare.com', database_path, broker_key)
    env.update({'EXOTEL_STREAM_URL': '', 'EXOTEL_STATUS_CALLBACK': '', 'VOICE_DEV_SIMULATION': '1', 'GOOGLE_CLOUD_AGENT_ENGINE_ID': '', 'SESSION_SERVICE_URI': '', 'LOGS_BUCKET_NAME': '', 'GEMINI_API_KEY': '', 'GOOGLE_API_KEY': ''})
    return env


def auxiliary_process_env(base):
    """Do not pass application credentials to the tunnel or proxy process."""
    excluded = ('EXOTEL_', 'GOOGLE_', 'GEMINI_', 'VENDOR_', 'VOICE_DEV_BROKER_KEY', 'CLOUDFLARE_')
    return {key: value for key, value in base.items() if not key.startswith(excluded)}


def discover_tunnel(process, *, timeout=45):
    lines = queue.Queue()
    def drain():
        for line in process.stdout:
            lines.put(line)
        lines.put(None)
    threading.Thread(target=drain, daemon=True).start()
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        try:
            line = lines.get(timeout=min(0.25, max(0.01, deadline-time.monotonic())))
        except queue.Empty:
            if process.poll() is not None:
                break
            continue
        if line is None:
            break
        match = URL_PATTERN.search(line)
        if match:
            # Continue draining without retaining logs once the address is known.
            def discard():
                while lines.get() is not None:
                    pass
            threading.Thread(target=discard, daemon=True).start()
            return match.group(0)
    raise RuntimeError('Cloudflare quick tunnel did not provide an address')


def tunnel_healthy(public_url: str, expected_instance: str | None = None) -> bool:
    try:
        with urlopen(public_url + '/telephony/exotel/health', timeout=3) as response:
            return response.status == 200 and (expected_instance is None or response.headers.get('X-Voice-Dev-Instance') == expected_instance)
    except Exception as exc:
        if os.getenv('VOICE_DEV_DEBUG') == '1':
            print(f'Tunnel health check failed: {type(exc).__name__}: {exc}', file=sys.stderr, flush=True)
        return False


def wait_until_ready(public_url, processes, *, timeout=120, expected_instance=None):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if any(process.poll() is not None for process in processes):
            raise RuntimeError('A required process stopped before the tunnel was ready')
        if tunnel_healthy(public_url, expected_instance):
            return
        time.sleep(0.5)
    raise RuntimeError('The development endpoint did not become healthy; check network and DNS. Set VOICE_DEV_DEBUG=1 for details.')


def stop(process):
    if process is None or process.poll() is not None:
        return
    with suppress(ProcessLookupError):
        process.terminate()
    try:
        process.wait(timeout=5)
    except subprocess.TimeoutExpired:
        with suppress(ProcessLookupError):
            process.kill()
        process.wait(timeout=5)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--app-port', type=int, default=18090)
    parser.add_argument('--tunnel-port', type=int, default=18091)
    parser.add_argument('--database', default=None)
    parser.add_argument('--simulate', action='store_true', help='Use a local fake carrier and isolated simulation database; no tunnel or calls')
    args = parser.parse_args()
    if not all(1024 <= port <= 65535 for port in (args.app_port, args.tunnel_port)) or args.app_port == args.tunnel_port:
        parser.error('Choose two different unprivileged ports')
    cloudflared = None if args.simulate else shutil.which('cloudflared')
    if not args.simulate and not cloudflared:
        parser.error('cloudflared is not installed')
    broker_key = os.getenv('VOICE_DEV_BROKER_KEY') or secrets.token_urlsafe(24)
    if not re.fullmatch(r'[A-Za-z0-9_-]{16,256}', broker_key):
        parser.error('VOICE_DEV_BROKER_KEY must be 16–256 URL-safe characters')
    proxy = tunnel = server = None
    try:
        if args.simulate:
            database = args.database or 'data/simulated-campaigns.db'
            env = simulation_env(os.environ, database, broker_key)
            server = subprocess.Popen([sys.executable, '-m', 'uvicorn', 'scripts.simulated_app:app', '--host', '127.0.0.1', '--port', str(args.app_port), '--no-proxy-headers'], env=env)
            wait_until_ready(f'http://127.0.0.1:{args.app_port}', (server,), timeout=30, expected_instance=env['VOICE_DEV_INSTANCE_ID'])
            print(f'Local simulation UI: http://127.0.0.1:{args.app_port}/campaign-ui', flush=True)
            if not os.getenv('VOICE_DEV_BROKER_KEY'):
                print(f'Temporary local broker key: {broker_key}', flush=True)
            print('Simulation only: no real calls, carrier callbacks, or model responses. Press Ctrl-C to stop.', flush=True)
            while server.poll() is None:
                time.sleep(0.5)
            raise RuntimeError('The simulation server stopped')
        proxy = subprocess.Popen([sys.executable, '-m', 'scripts.dev_tunnel_proxy', '--port', str(args.tunnel_port), '--target-port', str(args.app_port)], env=auxiliary_process_env(os.environ))
        tunnel = subprocess.Popen([cloudflared, 'tunnel', '--url', f'http://127.0.0.1:{args.tunnel_port}', '--no-autoupdate'], stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, bufsize=1, env=auxiliary_process_env(os.environ))
        public_url = discover_tunnel(tunnel)
        if os.getenv('VOICE_DEV_DEBUG') == '1':
            print(f'Discovered tunnel origin: {public_url}', file=sys.stderr, flush=True)
        if proxy.poll() is not None:
            raise RuntimeError('Local tunnel proxy could not start')
        env = development_env(os.environ, public_url, args.database or 'data/quick-tunnel-dev.db', broker_key)
        server = subprocess.Popen([sys.executable, '-m', 'uvicorn', 'app.fast_api_app:app', '--host', '127.0.0.1', '--port', str(args.app_port), '--no-proxy-headers'], env=env)
        print('Waiting for the temporary tunnel to become reachable (up to two minutes)…', flush=True)
        wait_until_ready(public_url, (server, tunnel, proxy), expected_instance=env['VOICE_DEV_INSTANCE_ID'])
        print(f'Local UI: http://127.0.0.1:{args.app_port}/campaign-ui', flush=True)
        print(f'Temporary tunnel: {public_url}', flush=True)
        if not os.getenv('VOICE_DEV_BROKER_KEY'):
            print(f'Temporary local broker key: {broker_key}', flush=True)
        print('Development only: outbound dialing and carrier callbacks are disabled. Press Ctrl-C to stop.', flush=True)
        next_health = time.monotonic() + 10
        while True:
            if server.poll() is not None or tunnel.poll() is not None or proxy.poll() is not None:
                raise RuntimeError('A required process stopped; shutting down the development session')
            if time.monotonic() >= next_health:
                if not tunnel_healthy(public_url, env['VOICE_DEV_INSTANCE_ID']):
                    raise RuntimeError('The tunnel health check failed; shutting down the development session')
                next_health = time.monotonic() + 10
            time.sleep(0.5)
    except KeyboardInterrupt:
        print('\nStopping development session.', flush=True)
        return 0
    except RuntimeError as exc:
        print(str(exc), file=sys.stderr)
        return 1
    finally:
        previous_handler = signal.signal(signal.SIGINT, signal.SIG_IGN)
        try:
            for process in (server, tunnel, proxy):
                try:
                    stop(process)
                except Exception as exc:
                    print(f'Could not stop a development process: {type(exc).__name__}', file=sys.stderr)
        finally:
            signal.signal(signal.SIGINT, previous_handler)
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
