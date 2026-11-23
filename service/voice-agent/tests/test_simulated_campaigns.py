"""Exercise the broker workflow with synthetic calls only."""
import json
import sqlite3

import pytest
from fastapi.testclient import TestClient
from starlette.websockets import WebSocketDisconnect

from scripts.dev_tunnel import simulation_env


def test_simulation_environment_clears_carrier_and_model_configuration():
    env = simulation_env({'EXOTEL_API_KEY': 'real', 'EXOTEL_ACCOUNT_SID': 'real', 'CALL_SUMMARY_MODEL': 'real', 'SESSION_SERVICE_URI': 'remote', 'LOGS_BUCKET_NAME': 'remote'}, '/tmp/simulation.db', 'local-simulation-test-key')
    for name in ('EXOTEL_API_KEY', 'EXOTEL_ACCOUNT_SID', 'EXOTEL_STREAM_URL', 'EXOTEL_STATUS_CALLBACK', 'CALL_SUMMARY_MODEL', 'SESSION_SERVICE_URI', 'LOGS_BUCKET_NAME'):
        assert env[name] == ''
    assert env['VOICE_DEV_SIMULATION'] == '1'
    assert env['CAMPAIGN_DB_PATH'] == '/tmp/simulation.db'


def test_simulation_refuses_existing_non_simulation_database(tmp_path):
    from scripts.simulated_app import ensure_simulation_database
    path = tmp_path / 'real.db'
    with sqlite3.connect(path) as database:
        database.execute('CREATE TABLE real_data (id INTEGER)')
        database.execute('INSERT INTO real_data VALUES (7)')
    with pytest.raises(RuntimeError, match='non-simulation'):
        ensure_simulation_database(str(path))
    with sqlite3.connect(path) as database:
        assert database.execute('SELECT id FROM real_data').fetchall() == [(7,)]


def test_simulation_refuses_production_and_live_credentials(tmp_path, monkeypatch):
    from scripts.simulated_app import validate_simulation_environment
    env = simulation_env({}, str(tmp_path / 'simulation.db'), 'local-simulation-test-key')
    for key, value in env.items():
        monkeypatch.setenv(key, value)
    monkeypatch.delenv('K_SERVICE', raising=False)
    monkeypatch.setenv('VOICE_PRODUCTION', 'true')
    with pytest.raises(RuntimeError, match='production'):
        validate_simulation_environment()
    monkeypatch.setenv('VOICE_PRODUCTION', '')
    monkeypatch.setenv('EXOTEL_API_KEY', 'must-not-use')
    with pytest.raises(RuntimeError, match='credentials'):
        validate_simulation_environment()


def test_broker_simulation_campaign_and_report(tmp_path, monkeypatch):
    from scripts.dev_tunnel import simulation_env
    env = simulation_env({}, str(tmp_path / 'simulation.db'), 'local-simulation-test-key')
    for key, value in env.items():
        monkeypatch.setenv(key, value)
    monkeypatch.delenv('K_SERVICE', raising=False)
    from scripts.simulated_app import app
    from app.campaign_worker import process_due
    auth = {'Authorization': 'Bearer local-simulation-test-key'}
    with TestClient(app) as client:
        assert client.get('/vendor/auth/config').json()['simulation'] is True
        assert client.get('/apps').status_code == 404
        assert 'Simulation mode' in client.get('/campaign-ui').text
        response = client.post('/vendor/campaigns', headers=auth, json={'name': 'Synthetic campaign', 'business_name': 'Test broker'})
        assert response.status_code == 201, response.text
        path = '/vendor/campaigns/' + response.json()['id']
        imported = client.post(path+'/sellers', headers=auth, json={'sellers': [
            {'phone_number': '+12025550100', 'seller_name': 'Synthetic seller'},
            {'phone_number': '+12025550101', 'seller_name': 'Synthetic busy', 'details': {'simulated_outcome': 'busy'}},
            {'phone_number': '+12025550102', 'seller_name': 'Synthetic future', 'scheduled_at': '2099-01-01T12:00:00+00:00'},
        ]})
        assert imported.json()['imported'] == 3
        assert client.put(path+'/budget', headers=auth, json={'currency': 'INR', 'estimated_cost_per_call_minor': 50, 'budget_minor': 100}).status_code == 200
        assert client.post(path+'/run', headers=auth).status_code == 200
        client.portal.call(process_due, app.state.campaign_store, app.state.outbound_call_service)
        report = client.get(path+'/calls', headers=auth).json()
        calls = {call['seller_name']: call for call in report['calls']}
        assert calls['Synthetic seller']['status'] == 'completed'
        assert calls['Synthetic seller']['summary'].startswith('Simulated result')
        assert calls['Synthetic busy']['status'] == 'busy'
        assert calls['Synthetic future']['status'] == 'queued'
        assert client.get(path+'/budget', headers=auth).json()['estimated_spend_minor'] == 100
        assert 'Simulated result' in client.get(path+'/report.csv', headers=auth).text
        assert client.post('/telephony/exotel/status', json={'EventType': 'answered'}).status_code == 403
        with pytest.raises(WebSocketDisconnect):
            with client.websocket_connect('/telephony/exotel/outbound-media'):
                pass
    with sqlite3.connect(tmp_path / 'simulation.db') as database:
        assert database.execute('SELECT version FROM simulation_database_marker').fetchone() == (1,)
