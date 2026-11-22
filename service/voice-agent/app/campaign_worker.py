"""Best-effort polling worker; durable campaign state lives in the database."""
import asyncio
import logging

from sqlalchemy import or_, select

from app.campaign_store import CallRecord, utc_now
from app.call_summaries import process_summary_jobs, recover_missing_summary_jobs
from app.outbound_calls import CallUnavailableError
from app.exotel_client import ExotelCallError
from app.vendor_campaigns import SellerCallDetails, VendorCampaign

logger = logging.getLogger(__name__)


async def process_due(store, service):
    async with store._session() as session:
        result = await session.execute(select(CallRecord.id).join(VendorCampaign, CallRecord.campaign_id == VendorCampaign.campaign_id).outerjoin(SellerCallDetails, SellerCallDetails.call_id == CallRecord.id).where(VendorCampaign.enabled.is_(True), VendorCampaign.scheduled_at <= utc_now(), CallRecord.status == "queued", or_(SellerCallDetails.scheduled_at.is_(None), SellerCallDetails.scheduled_at <= utc_now())).order_by(CallRecord.created_at).limit(20))
        ids = list(result.scalars())
    for call_id in ids:
        try:
            await service.start_scheduled_call(call_id)
        except (CallUnavailableError, ExotelCallError):
            logger.warning("Could not start call %s", call_id)
        except Exception:
            logger.exception("Unexpected call dispatch failure for %s", call_id)


async def worker(app):
    while True:
        try:
            count = await app.state.campaign_store.flag_stale_unbound_calls()
            if count:
                logger.warning("Held %s stale dial requests for reconciliation", count)
        except Exception:
            logger.exception("Stale dial reconciliation scan failed")
        service = getattr(app.state, "outbound_call_service", None)
        if service and getattr(app.state, "exotel_callback_verifier", None) and getattr(app.state, "exotel_stream_verifier", None):
            try:
                await process_due(app.state.campaign_store, service)
            except Exception:
                logger.exception("Campaign dispatch failed")
        try:
            await recover_missing_summary_jobs(app.state.campaign_store)
            await process_summary_jobs(app.state.campaign_store)
        except Exception:
            logger.exception("Summary worker failed")
        await asyncio.sleep(5)
