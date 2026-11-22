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
        async def start_scheduled_call(self, call_id):
            await db.claim_scheduled_call(call_id)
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
        async def start_scheduled_call(self, call_id):
            await db.claim_scheduled_call(call_id)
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
            assert budget['limit_enforced'] is True
    finally:
        asyncio.run(db.close())


def test_budget_concurrent_claims_pause_and_uncertain_call(tmp_path, monkeypatch):
    from app.exotel_client import ExotelCallError
    from app.outbound_calls import OutboundCallService
    monkeypatch.setenv('VENDOR_API_KEYS', '{"alpha":"key-a"}')
    db = CampaignStore(f"sqlite+aiosqlite:///{tmp_path / 'limits.db'}")
    asyncio.run(db.initialize())
    app = FastAPI()
    app.include_router(router)
    app.state.campaign_store = db
    class FakeCarrier:
        def __init__(self):
            self.calls = []
        async def request_call(self, *, phone_number, call_id):
            self.calls.append(call_id)
            raise ExotelCallError('unknown')
    carrier = FakeCarrier()
    service = OutboundCallService(db, carrier)
    app.state.outbound_call_service = service
    app.state.exotel_callback_verifier = app.state.exotel_stream_verifier = lambda x: True
    try:
        with TestClient(app) as client:
            auth = {'Authorization': 'Bearer key-a'}
            campaign = client.post('/vendor/campaigns', headers=auth, json={'name': 'Test', 'business_name': 'Broker'}).json()
            path = '/vendor/campaigns/' + campaign['id']
            client.post(path+'/sellers', headers=auth, json={'sellers': [{'phone_number': '+919876543210'}, {'phone_number': '+919876543211'}]})
            client.put(path+'/budget', headers=auth, json={'currency': 'INR', 'estimated_cost_per_call_minor': 250, 'budget_minor': 250})
            client.post(path+'/run', headers=auth)
            calls = client.get(path+'/calls', headers=auth).json()['calls']
            async def race():
                return await asyncio.gather(*(service.start_scheduled_call(c['id']) for c in calls), return_exceptions=True)
            results = asyncio.run(race())
            assert len(carrier.calls) == 1
            assert sum(isinstance(result, ExotelCallError) for result in results) == 1
            report = client.get(path+'/budget', headers=auth).json()
            assert report['estimated_spend_minor'] == 250
            assert report['remaining_budget_minor'] == 0
            assert client.post(path+'/pause', headers=auth).status_code == 200
            remaining = next(c for c in client.get(path+'/calls', headers=auth).json()['calls'] if c['status'] == 'queued')
            assert asyncio.run(db.claim_scheduled_call(remaining['id'])) is None
            assert len(carrier.calls) == 1
    finally:
        asyncio.run(db.close())


def test_summary_jobs_retry_and_vendor_isolation(tmp_path, monkeypatch):
    from sqlalchemy import update
    from app.campaign_store import utc_now
    from app.call_summaries import SummaryJob, enqueue_summary, process_summary_jobs
    import app.call_summaries as summaries

    monkeypatch.setenv('VENDOR_API_KEYS', '{"alpha":"key-a","beta":"key-b"}')
    monkeypatch.delenv('CALL_SUMMARY_MODEL', raising=False)
    db = CampaignStore(f"sqlite+aiosqlite:///{tmp_path / 'summary-jobs.db'}")
    asyncio.run(db.initialize())
    app = FastAPI()
    app.include_router(router)
    app.state.campaign_store = db
    a, b = {'Authorization': 'Bearer key-a'}, {'Authorization': 'Bearer key-b'}
    try:
        with TestClient(app) as client:
            campaign = client.post('/vendor/campaigns', headers=a, json={'name': 'Test', 'business_name': 'Broker'}).json()
            path = '/vendor/campaigns/' + campaign['id']
            client.post(path+'/sellers', headers=a, json={'sellers': [{'phone_number': '+919876543210'}]})
            call_id = client.get(path+'/calls', headers=a).json()['calls'][0]['id']
            asyncio.run(db.append_transcript(call_id, 'Seller', 'Example'))
            asyncio.run(enqueue_summary(db, call_id))
            assert client.get(path+'/calls', headers=a).json()['calls'][0]['summary_status'] == 'not_configured'
            monkeypatch.setenv('CALL_SUMMARY_MODEL', 'test-model')
            attempts = []
            async def fail(store, current_id):
                attempts.append(current_id)
                raise RuntimeError('unavailable')
            monkeypatch.setattr(summaries, 'summarize_call', fail)
            async def run_attempt():
                async with db._session() as session:
                    await session.execute(update(SummaryJob).where(SummaryJob.call_id == call_id).values(next_attempt_at=utc_now()))
                    await session.commit()
                await process_summary_jobs(db)
            for _ in range(3):
                asyncio.run(run_attempt())
            assert len(attempts) == 3
            assert client.get(path+'/calls', headers=a).json()['calls'][0]['summary_status'] == 'failed'
            retry = path+'/calls/'+call_id+'/summary/retry'
            assert client.post(retry, headers=b).status_code == 404
            assert client.post(retry, headers=a).json()['status'] == 'pending'
    finally:
        asyncio.run(db.close())


def test_reconcile_unknown_call_is_tenant_scoped_and_never_redials(tmp_path, monkeypatch):
    from app.exotel_client import ExotelCallError
    from app.outbound_calls import OutboundCallService
    monkeypatch.setenv('VENDOR_API_KEYS', '{"alpha":"key-a","beta":"key-b"}')
    db = CampaignStore(f"sqlite+aiosqlite:///{tmp_path / 'reconcile.db'}")
    asyncio.run(db.initialize())
    app = FastAPI()
    app.include_router(router)
    app.state.campaign_store = db
    class FakeCarrier:
        def __init__(self):
            self.calls = 0
        async def request_call(self, **kwargs):
            self.calls += 1
            raise ExotelCallError('uncertain')
    carrier = FakeCarrier()
    app.state.outbound_call_service = OutboundCallService(db, carrier)
    app.state.exotel_callback_verifier = app.state.exotel_stream_verifier = lambda x: True
    try:
        with TestClient(app) as client:
            a, b = {'Authorization': 'Bearer key-a'}, {'Authorization': 'Bearer key-b'}
            campaign = client.post('/vendor/campaigns', headers=a, json={'name': 'Test', 'business_name': 'Broker'}).json()
            path = '/vendor/campaigns/' + campaign['id']
            client.post(path+'/sellers', headers=a, json={'sellers': [{'phone_number': '+919876543210'}]})
            client.post(path+'/run', headers=a)
            asyncio.run(process_due(db, app.state.outbound_call_service))
            record = client.get(path+'/calls', headers=a).json()['calls'][0]
            assert record['status'] == 'dial_outcome_unknown'
            reconcile = path+'/calls/'+record['id']+'/reconcile'
            payload = {'resolution': 'no_call_created', 'evidence': 'Checked Exotel call history'}
            assert client.post(reconcile, headers=b, json=payload).status_code == 404
            assert client.post(reconcile, headers=a, json=payload).status_code == 200
            assert client.post(reconcile, headers=a, json=payload).status_code == 409
            assert client.get(path+'/calls', headers=a).json()['calls'][0]['status'] == 'failed'
            import pytest
            with pytest.raises(ValueError):
                asyncio.run(db.bind_exotel_call(record['id'], 'late-provider-id'))
            assert client.get(path+'/calls/'+record['id']+'/reconciliations', headers=a).json()[0]['evidence'] == payload['evidence']
            asyncio.run(process_due(db, app.state.outbound_call_service))
            assert carrier.calls == 1
    finally:
        asyncio.run(db.close())


def test_google_roles_and_reconciliation_attribution(tmp_path, monkeypatch):
    import app.vendor_campaigns as vendor_campaigns
    from sqlalchemy import update
    from app.campaign_store import CallRecord
    monkeypatch.setenv('GOOGLE_SIGNIN_CLIENT_ID', 'client-id')
    monkeypatch.delenv('VENDOR_API_KEYS', raising=False)
    monkeypatch.setenv('VENDOR_GOOGLE_USERS', json.dumps({
        'admin-sub': {'vendor_id': 'alpha', 'role': 'admin'},
        'operator-sub': {'vendor_id': 'alpha', 'role': 'operator'},
        'viewer-sub': {'vendor_id': 'alpha', 'role': 'viewer'},
        'other-sub': {'vendor_id': 'beta', 'role': 'admin'},
    }))
    def verify(token, request, audience):
        if token not in ('admin-sub', 'operator-sub', 'viewer-sub', 'other-sub'):
            raise ValueError('invalid')
        return {'sub': token}
    monkeypatch.setattr(vendor_campaigns.id_token, 'verify_oauth2_token', verify)
    db = CampaignStore(f"sqlite+aiosqlite:///{tmp_path / 'roles.db'}")
    asyncio.run(db.initialize())
    app = FastAPI()
    app.include_router(router)
    app.state.campaign_store = db
    headers = lambda sub: {'Authorization': 'Bearer '+sub}
    try:
        with TestClient(app) as client:
            payload = {'name': 'Test', 'business_name': 'Broker'}
            assert client.post('/vendor/campaigns', headers=headers('viewer-sub'), json=payload).status_code == 403
            campaign = client.post('/vendor/campaigns', headers=headers('operator-sub'), json=payload).json()
            path = '/vendor/campaigns/'+campaign['id']
            assert client.get(path, headers=headers('viewer-sub')).status_code == 200
            assert client.get(path, headers=headers('other-sub')).status_code == 404
            budget = {'currency': 'INR', 'estimated_cost_per_call_minor': 100, 'budget_minor': 500}
            assert client.put(path+'/budget', headers=headers('operator-sub'), json=budget).status_code == 403
            assert client.put(path+'/budget', headers=headers('admin-sub'), json=budget).status_code == 200
            client.post(path+'/sellers', headers=headers('operator-sub'), json={'sellers': [{'phone_number': '+919876543210'}]})
            call_id = client.get(path+'/calls', headers=headers('viewer-sub')).json()['calls'][0]['id']
            async def make_uncertain():
                async with db._session() as session:
                    await session.execute(update(CallRecord).where(CallRecord.id == call_id).values(status='dial_outcome_unknown'))
                    await session.commit()
            asyncio.run(make_uncertain())
            url = path+'/calls/'+call_id+'/reconcile'
            data = {'resolution': 'no_call_created', 'evidence': 'Checked carrier records'}
            assert client.post(url, headers=headers('viewer-sub'), json=data).status_code == 403
            assert client.post(url, headers=headers('operator-sub'), json=data).status_code == 200
            assert client.get(path+'/calls/'+call_id+'/reconciliations', headers=headers('viewer-sub')).json()[0]['actor_id'] == 'google:operator-sub'
    finally:
        asyncio.run(db.close())


def test_production_requires_explicit_google_roles_and_rejects_shared_keys(monkeypatch):
    import pytest
    from fastapi import HTTPException
    import app.vendor_campaigns as vendor_campaigns
    monkeypatch.setenv('VOICE_PRODUCTION', 'true')
    monkeypatch.setenv('GOOGLE_SIGNIN_CLIENT_ID', 'client-id')
    monkeypatch.setenv('VENDOR_API_KEYS', '{"alpha":"local-key"}')
    monkeypatch.setenv('VENDOR_GOOGLE_USERS', json.dumps({'legacy-sub': 'alpha', 'user-sub': {'vendor_id': 'alpha', 'role': 'viewer'}}))
    def verify(token, request, audience):
        if token in ('legacy-sub', 'user-sub'):
            return {'sub': token}
        raise ValueError('invalid')
    monkeypatch.setattr(vendor_campaigns.id_token, 'verify_oauth2_token', verify)
    for token in ('local-key', 'legacy-sub'):
        with pytest.raises(HTTPException) as exc:
            vendor_campaigns.resolve_identity('Bearer '+token)
        assert exc.value.status_code == 401
    assert vendor_campaigns.resolve_identity('Bearer user-sub') == ('alpha', 'google:user-sub', 'viewer')
    assert vendor_campaigns.auth_config()['local_keys_allowed'] is False
