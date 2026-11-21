import asyncio
import json

from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.campaign_store import CampaignStore
from app.vendor_campaigns import router
from app.campaign_worker import process_due


def test_vendor_campaigns_and_dispatch(tmp_path, monkeypatch):
    monkeypatch.setenv("VENDOR_API_KEYS", json.dumps({"alpha": "secret-a", "beta": "secret-b"}))
    db = CampaignStore(f"sqlite+aiosqlite:///{tmp_path / 'test.db'}")
    asyncio.run(db.initialize())
    app = FastAPI()
    app.include_router(router)
    app.state.campaign_store = db
    a, b = {"Authorization": "Bearer secret-a"}, {"Authorization": "Bearer secret-b"}
    class FakeService:
        async def start_call(self, call_id):
            await db.claim_queued_call(call_id)
    app.state.outbound_call_service = FakeService()
    app.state.exotel_callback_verifier = app.state.exotel_stream_verifier = lambda x: True
    try:
        with TestClient(app) as client:
            assert client.get('/vendor/campaigns').status_code == 401
            campaign = client.post('/vendor/campaigns', headers=a, json={"name": "Test", "business_name": "Acme", "prompt": "Ask about services", "business_info": "Open weekdays"}).json()
            path = '/vendor/campaigns/' + campaign['id']
            assert client.get(path, headers=b).status_code == 404
            assert client.get('/vendor/campaigns', headers=b).json() == []
            assert client.post(path+'/sellers', headers=a, json={"sellers": [{"phone_number": "bad"}]}).status_code == 422
            assert client.post(path+'/sellers/csv', headers=a, files={"file": ("s.csv", b"seller_name,phone_number\nAlice,+919876543210\n", "text/csv")}).json() == {"imported": 1}
            assert client.post(path+'/run', headers=a).status_code == 200
            asyncio.run(process_due(db, app.state.outbound_call_service))
            calls = client.get(path+'/calls', headers=a).json()
            assert calls['metrics'] == {"dialing": 1}
            assert 'Alice' in client.get(path+'/report.csv', headers=a).text
            assert client.get(path+'/report.csv', headers=b).status_code == 404
    finally:
        asyncio.run(db.close())


def test_google_signin_maps_verified_subject_to_vendor(monkeypatch):
    from app.vendor_campaigns import vendor
    import app.vendor_campaigns as vendor_campaigns
    from fastapi import HTTPException
    import pytest

    monkeypatch.setenv('GOOGLE_SIGNIN_CLIENT_ID', 'client-id')
    monkeypatch.setenv('VENDOR_GOOGLE_USERS', '{"subject-1":"alpha"}')
    monkeypatch.delenv('VENDOR_API_KEYS', raising=False)
    def verify(token, request, audience):
        assert audience == 'client-id'
        if token == 'signed-token':
            return {'sub': 'subject-1'}
        raise ValueError('invalid token')
    monkeypatch.setattr(vendor_campaigns.id_token, 'verify_oauth2_token', verify)
    assert vendor('Bearer signed-token') == 'alpha'
    with pytest.raises(HTTPException):
        vendor('Bearer bad-token')


def test_summary_is_saved_and_scoped_in_reports(tmp_path, monkeypatch):
    from types import SimpleNamespace
    import app.call_summaries as summaries

    monkeypatch.setenv('VENDOR_API_KEYS', '{"alpha":"key-a","beta":"key-b"}')
    monkeypatch.setenv('CALL_SUMMARY_MODEL', 'test-model')
    class Models:
        async def generate_content(self, **kwargs):
            assert 'Seller: I sell shoes' in kwargs['contents']
            return SimpleNamespace(text='Seller sells shoes.')
    monkeypatch.setattr(summaries.genai, 'Client', lambda: SimpleNamespace(aio=SimpleNamespace(models=Models())))
    db = CampaignStore(f"sqlite+aiosqlite:///{tmp_path / 'summaries.db'}")
    asyncio.run(db.initialize())
    app = FastAPI()
    app.include_router(router)
    app.state.campaign_store = db
    a = {'Authorization': 'Bearer key-a'}
    b = {'Authorization': 'Bearer key-b'}
    try:
        with TestClient(app) as client:
            c = client.post('/vendor/campaigns', headers=a, json={'name': 'Test', 'business_name': 'Business'}).json()
            path = '/vendor/campaigns/' + c['id']
            client.post(path + '/sellers', headers=a, json={'sellers': [{'phone_number': '+919876543210'}]})
            call_id = client.get(path + '/calls', headers=a).json()['calls'][0]['id']
            asyncio.run(db.append_transcript(call_id, 'Seller', 'I sell shoes'))
            asyncio.run(summaries.summarize_call(db, call_id))
            assert client.get(path + '/calls', headers=a).json()['calls'][0]['summary'] == 'Seller sells shoes.'
            assert 'Seller sells shoes.' in client.get(path + '/report.csv', headers=a).text
            assert client.get(path + '/calls', headers=b).status_code == 404
    finally:
        asyncio.run(db.close())


def test_import_schedule_details_spreadsheet_and_budget(tmp_path, monkeypatch):
    import io
    from openpyxl import Workbook
    monkeypatch.setenv('VENDOR_API_KEYS', '{"alpha":"key-a","beta":"key-b"}')
    db = CampaignStore(f"sqlite+aiosqlite:///{tmp_path / 'import.db'}")
    asyncio.run(db.initialize())
    app = FastAPI()
    app.include_router(router)
    app.state.campaign_store = db
    auth = {'Authorization': 'Bearer key-a'}
    class FakeService:
        async def start_call(self, call_id):
            await db.claim_queued_call(call_id)
    app.state.outbound_call_service = FakeService()
    app.state.exotel_callback_verifier = app.state.exotel_stream_verifier = lambda x: True
    try:
        with TestClient(app) as client:
            c = client.post('/vendor/campaigns', headers=auth, json={'name': 'Test', 'business_name': 'Broker'}).json()
            path = '/vendor/campaigns/' + c['id']
            workbook = Workbook()
            sheet = workbook.active
            sheet.append(['phone_number', 'seller_name', 'scheduled_at', 'city'])
            sheet.append(['+919876543210', 'Later', '2099-01-01T12:00:00+05:30', 'Mumbai'])
            sheet.append(['+919876543211', 'Now', None, 'Delhi'])
            data = io.BytesIO()
            workbook.save(data)
            response = client.post(path + '/sellers/csv', headers=auth, files={'file': ('sellers.xlsx', data.getvalue())})
            assert response.status_code == 200, response.text
            assert response.json()['imported'] == 2
            assert client.post(path + '/sellers', headers=auth, json={'sellers': [{'phone_number': '+919876543212', 'scheduled_at': '2099-01-01T12:00:00'}]}).status_code == 422
            assert client.put(path + '/budget', headers=auth, json={'currency': 'INR', 'estimated_cost_per_call_minor': 250, 'budget_minor': 1000}).status_code == 200
            assert client.post(path + '/run', headers=auth).status_code == 200
            asyncio.run(process_due(db, app.state.outbound_call_service))
            calls = client.get(path + '/calls', headers=auth).json()['calls']
            by_name = {c['seller_name']: c for c in calls}
            assert by_name['Later']['status'] == 'queued'
            assert by_name['Later']['details'] == {'city': 'Mumbai'}
            assert by_name['Now']['status'] == 'dialing'
            assert by_name['Now']['estimated_charge_minor'] == 250
            budget = client.get(path + '/budget', headers=auth).json()
            assert budget['estimated_spend_minor'] == 250
            assert budget['remaining_budget_minor'] == 750
            assert budget['limit_enforced'] is False
    finally:
        asyncio.run(db.close())
