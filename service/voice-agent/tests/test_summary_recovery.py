"""Recovery of summary jobs without a real model or telephone call."""
import asyncio
from datetime import timedelta
from uuid import uuid4

import pytest
from sqlalchemy import select

from app.call_summaries import CallSummary, SummaryJob, recover_missing_summary_jobs
from app.campaign_store import CallRecord, Campaign, CampaignStore, utc_now


@pytest.mark.asyncio
async def test_recover_missing_and_late_transcript_jobs(tmp_path):
    store = CampaignStore(f"sqlite+aiosqlite:///{tmp_path / 'recovery.db'}")
    await store.initialize()
    ids = [str(uuid4()) for _ in range(5)]
    campaign_id = str(uuid4())
    try:
        async with store._session() as session:
            session.add(Campaign(id=campaign_id, name='Test', business_name='Broker', approved=True))
            await session.flush()
            old = utc_now() - timedelta(minutes=3)
            session.add_all([
                CallRecord(id=ids[0], campaign_id=campaign_id, phone_number='+919876543210', status='completed', completed_at=old, transcript='Seller: Hello\n'),
                CallRecord(id=ids[1], campaign_id=campaign_id, phone_number='+919876543211', status='completed', completed_at=old, transcript=''),
                CallRecord(id=ids[2], campaign_id=campaign_id, phone_number='+919876543212', status='completed', completed_at=utc_now(), transcript='Seller: Recent\n'),
                CallRecord(id=ids[3], campaign_id=campaign_id, phone_number='+919876543213', status='answered', transcript='Seller: Active\n'),
                CallRecord(id=ids[4], campaign_id=campaign_id, phone_number='+919876543214', status='completed', completed_at=old, transcript='Seller: Already done\n'),
            ])
            await session.flush()
            session.add(CallSummary(call_id=ids[4], summary='Existing', model='fake'))
            await session.commit()
        await asyncio.gather(recover_missing_summary_jobs(store), recover_missing_summary_jobs(store))
        async with store._session() as session:
            jobs = (await session.execute(select(SummaryJob))).scalars().all()
            assert {job.call_id: job.status for job in jobs} == {ids[0]: 'pending', ids[1]: 'no_transcript'}
        await store.append_transcript(ids[1], 'Seller', 'Late transcript')
        await recover_missing_summary_jobs(store)
        async with store._session() as session:
            assert (await session.get(SummaryJob, ids[1])).status == 'pending'
            assert await session.get(SummaryJob, ids[2]) is None
            assert await session.get(SummaryJob, ids[3]) is None
            assert await session.get(SummaryJob, ids[4]) is None
    finally:
        await store.close()
