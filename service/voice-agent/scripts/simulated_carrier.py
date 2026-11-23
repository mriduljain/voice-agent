"""Development-only campaign results; never calls a carrier or model."""
from __future__ import annotations

import json
from uuid import uuid4

from app.call_summaries import CallSummary
from app.outbound_calls import CallUnavailableError
from app.vendor_campaigns import SellerCallDetails


class SimulatedOutboundCallService:
    """Use the real reservation rules and write clearly synthetic results."""

    def __init__(self, store):
        self.store = store

    async def start_scheduled_call(self, call_id):
        call = await self.store.claim_scheduled_call(call_id)
        if call is None:
            raise CallUnavailableError('Call is not available for simulation')
        async with self.store._session() as session:
            details = await session.get(SellerCallDetails, call.id)
            values = json.loads(details.details_json) if details else {}
        outcome = values.get('simulated_outcome', 'completed').lower()
        if outcome not in ('completed', 'busy', 'no-answer', 'failed'):
            outcome = 'completed'
        sid = 'simulation-' + str(uuid4())
        if outcome == 'completed':
            await self.store.record_carrier_event(call.id, sid, status='answered', stream_sid='simulation-' + str(uuid4()))
            await self.store.append_transcript(call.id, 'Agent', '[Simulated conversation; no real call was placed.]')
            await self.store.append_transcript(call.id, 'Seller', '[Synthetic response; no seller was contacted.]')
            async with self.store._session() as session:
                session.add(CallSummary(call_id=call.id, summary='Simulated result: no live conversation took place.', model='simulation'))
                await session.commit()
        return await self.store.record_carrier_event(call.id, sid, status=outcome)
