"""Optional integration checks against an isolated, migrated PostgreSQL database."""
import asyncio
import os
from datetime import timedelta
from uuid import uuid4

import pytest
from sqlalchemy import select

from app.campaign_store import CallRecord, Campaign, CampaignStore, utc_now
from app.outbound_calls import CallUnavailableError, OutboundCallService
from app.vendor_campaigns import CallBudgetReservation, CampaignBudget, VendorCampaign


@pytest.mark.asyncio
async def test_postgres_multiworker_budget_and_restart():
    uri = os.getenv('TEST_POSTGRES_DATABASE_URI')
    if not uri:
        pytest.skip('Set TEST_POSTGRES_DATABASE_URI to an isolated migrated PostgreSQL database')
    first, second = CampaignStore(uri), CampaignStore(uri)
    await first.initialize(require_migrations=True)
    await second.initialize(require_migrations=True)
    campaign_id = str(uuid4())
    call_ids = [str(uuid4()), str(uuid4())]
    try:
        async with first._session() as session:
            session.add(Campaign(id=campaign_id, name='Concurrency test', business_name='Test broker', approved=True))
            await session.flush()
            session.add(VendorCampaign(campaign_id=campaign_id, vendor_id='postgres-test', prompt='', business_info='', enabled=True, scheduled_at=utc_now()-timedelta(minutes=1)))
            session.add(CampaignBudget(campaign_id=campaign_id, currency='INR', estimated_cost_per_call_minor=250, budget_minor=250))
            session.add_all([CallRecord(id=call_id, campaign_id=campaign_id, phone_number='+919876543210', status='queued') for call_id in call_ids])
            await session.commit()
        class FakeCarrier:
            def __init__(self):
                self.calls = []
            async def request_call(self, *, phone_number, call_id):
                self.calls.append(call_id)
                return 'fake-sid-' + call_id
        carrier = FakeCarrier()
        workers = [OutboundCallService(first, carrier), OutboundCallService(second, carrier)]
        outcomes = await asyncio.gather(*(worker.start_scheduled_call(call_id) for worker, call_id in zip(workers, call_ids)), return_exceptions=True)
        assert sum(isinstance(item, CallUnavailableError) for item in outcomes) == 1
        assert len(carrier.calls) == 1
        await first.close()
        first = CampaignStore(uri)
        await first.initialize(require_migrations=True)
        async with first._session() as session:
            rows = (await session.execute(select(CallBudgetReservation).where(CallBudgetReservation.campaign_id == campaign_id))).scalars().all()
            assert len(rows) == 1
            assert rows[0].amount_minor == 250
            records = (await session.execute(select(CallRecord).where(CallRecord.campaign_id == campaign_id))).scalars().all()
            assert sorted(record.status for record in records) == ['dialing', 'queued']
    finally:
        await first.close()
        await second.close()


@pytest.mark.asyncio
async def test_postgres_expired_summary_lease_recovers_after_worker_restart(monkeypatch):
    from app.call_summaries import CallSummary, SummaryJob, process_summary_jobs
    import app.call_summaries as summaries
    uri = os.getenv('TEST_POSTGRES_DATABASE_URI')
    if not uri:
        pytest.skip('Set TEST_POSTGRES_DATABASE_URI to an isolated migrated PostgreSQL database')
    monkeypatch.setenv('CALL_SUMMARY_MODEL', 'simulated-model')
    first, second = CampaignStore(uri), CampaignStore(uri)
    await first.initialize(require_migrations=True)
    await second.initialize(require_migrations=True)
    campaign_id, call_id = str(uuid4()), str(uuid4())
    try:
        async with first._session() as session:
            session.add(Campaign(id=campaign_id, name='Restart test', business_name='Test broker', approved=True))
            await session.flush()
            session.add(CallRecord(id=call_id, campaign_id=campaign_id, phone_number='+919876543210', status='completed', transcript='Seller: Example\n'))
            await session.flush()
            session.add(SummaryJob(call_id=call_id, status='processing', attempts=1, lease_token='old-worker', lease_until=utc_now()-timedelta(minutes=1), next_attempt_at=utc_now()))
            await session.commit()
        await first.close()
        first = CampaignStore(uri)
        await first.initialize(require_migrations=True)
        seen = []
        async def fake_summary(store, current_id):
            seen.append(current_id)
            await asyncio.sleep(0.05)
            async with store._session() as session:
                session.add(CallSummary(call_id=current_id, summary='Example', model='simulated-model'))
                await session.commit()
        monkeypatch.setattr(summaries, 'summarize_call', fake_summary)
        await asyncio.gather(process_summary_jobs(first), process_summary_jobs(second))
        assert seen.count(call_id) == 1
        async with first._session() as session:
            job = await session.get(SummaryJob, call_id)
            assert job.status == 'completed'
            assert job.attempts == 2
    finally:
        await first.close()
        await second.close()


@pytest.mark.asyncio
async def test_postgres_recovers_missing_summary_job():
    from app.call_summaries import SummaryJob, recover_missing_summary_jobs
    uri = os.getenv('TEST_POSTGRES_DATABASE_URI')
    if not uri:
        pytest.skip('Set TEST_POSTGRES_DATABASE_URI to an isolated migrated PostgreSQL database')
    first, second = CampaignStore(uri), CampaignStore(uri)
    await first.initialize(require_migrations=True)
    await second.initialize(require_migrations=True)
    campaign_id, call_id = str(uuid4()), str(uuid4())
    try:
        async with first._session() as session:
            session.add(Campaign(id=campaign_id, name='Recovery test', business_name='Broker', approved=True))
            await session.flush()
            session.add(CallRecord(id=call_id, campaign_id=campaign_id, phone_number='+919876543210', status='completed', completed_at=utc_now()-timedelta(minutes=3), transcript='Seller: Example\n'))
            await session.commit()
        await asyncio.gather(recover_missing_summary_jobs(first), recover_missing_summary_jobs(second))
        async with first._session() as session:
            job = await session.get(SummaryJob, call_id)
            assert job is not None and job.status == 'pending'
    finally:
        await first.close()
        await second.close()


@pytest.mark.asyncio
async def test_postgres_simulated_campaign_api_survives_restart(monkeypatch):
    """Exercise imports, scheduling, reports and persisted budgets without a carrier."""
    import httpx
    from fastapi import FastAPI
    from app.campaign_worker import process_due
    from app.vendor_campaigns import router
    from scripts.simulated_carrier import SimulatedOutboundCallService

    uri = os.getenv('TEST_POSTGRES_DATABASE_URI')
    if not uri:
        pytest.skip('Set TEST_POSTGRES_DATABASE_URI to an isolated migrated PostgreSQL database')
    monkeypatch.setenv('VENDOR_API_KEYS', '{"postgres-broker":"local-test-key"}')
    store = CampaignStore(uri)
    await store.initialize(require_migrations=True)
    app = FastAPI()
    app.include_router(router)
    app.state.campaign_store = store
    app.state.outbound_call_service = SimulatedOutboundCallService(store)
    app.state.exotel_callback_verifier = app.state.exotel_stream_verifier = lambda request: False
    headers = {'Authorization': 'Bearer local-test-key'}
    try:
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url='http://test', headers=headers) as client:
            response = await client.post('/vendor/campaigns', json={'name': 'Postgres rehearsal', 'business_name': 'Test broker'})
            assert response.status_code == 201
            path = '/vendor/campaigns/' + response.json()['id']
            csv_data = b'seller_name,phone_number,simulated_outcome,scheduled_at\nDemo Now,+12025550100,completed,\nDemo Later,+12025550101,busy,2099-01-01T12:00:00+00:00\n'
            response = await client.post(path + '/sellers/csv', files={'file': ('sellers.csv', csv_data, 'text/csv')})
            assert response.json() == {'imported': 2}
            assert (await client.put(path + '/budget', json={'currency': 'INR', 'estimated_cost_per_call_minor': 50, 'budget_minor': 100})).status_code == 200
            assert (await client.post(path + '/run')).status_code == 200
            await process_due(store, app.state.outbound_call_service)
            await store.close()
            store = CampaignStore(uri)
            await store.initialize(require_migrations=True)
            app.state.campaign_store = store
            calls = (await client.get(path + '/calls')).json()['calls']
            by_name = {call['seller_name']: call for call in calls}
            assert by_name['Demo Now']['status'] == 'completed'
            assert by_name['Demo Later']['status'] == 'queued'
            assert 'Simulated result' in (await client.get(path + '/report.csv')).text
            budget = (await client.get(path + '/budget')).json()
            assert budget['estimated_spend_minor'] == 50
            assert budget['remaining_budget_minor'] == 50
    finally:
        await store.close()
