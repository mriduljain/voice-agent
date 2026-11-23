"""Persistent campaign and call records for local and Cloud Run deployments."""

from __future__ import annotations

import os
from contextlib import asynccontextmanager
from datetime import datetime, timedelta, timezone
from pathlib import Path
from uuid import uuid4

from sqlalchemy import DateTime, ForeignKey, Index, Integer, String, Text, case, func, or_, select, update
from sqlalchemy.ext.asyncio import (
    AsyncEngine,
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, relationship

from app.production_routes import is_production


class Base(DeclarativeBase):
    pass


def utc_now() -> datetime:
    return datetime.now(timezone.utc)


class Campaign(Base):
    __tablename__ = "campaigns"

    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    name: Mapped[str] = mapped_column(String(200), nullable=False)
    business_name: Mapped[str] = mapped_column(String(200), nullable=False)
    approved: Mapped[bool] = mapped_column(default=False, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now)
    approved_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)

    calls: Mapped[list[CallRecord]] = relationship(
        back_populates="campaign", cascade="all, delete-orphan"
    )


class CallRecord(Base):
    __tablename__ = "call_records"
    __table_args__ = (Index("ix_call_records_status_completed_at", "status", "completed_at"),)

    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    campaign_id: Mapped[str] = mapped_column(ForeignKey("campaigns.id"), index=True)
    seller_name: Mapped[str | None] = mapped_column(String(200), nullable=True)
    phone_number: Mapped[str] = mapped_column(String(32), nullable=False)
    status: Mapped[str] = mapped_column(String(32), default="queued", nullable=False)
    exotel_call_sid: Mapped[str | None] = mapped_column(String(100), nullable=True)
    stream_sid: Mapped[str | None] = mapped_column(String(100), nullable=True)
    transcript: Mapped[str] = mapped_column(Text, default="", nullable=False)
    outcome: Mapped[str | None] = mapped_column(String(100), nullable=True)
    trace_uri: Mapped[str | None] = mapped_column(String(500), nullable=True)
    error: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now)
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    answered_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)

    campaign: Mapped[Campaign] = relationship(back_populates="calls")


class CampaignStore:
    """Async persistence for campaigns and individual call records."""

    def __init__(self, database_uri: str) -> None:
        self.database_uri = database_uri
        self.engine: AsyncEngine | None = None
        self.session_factory: async_sessionmaker[AsyncSession] | None = None

    async def initialize(self, *, require_migrations: bool = False) -> None:
        self.engine = create_async_engine(self.database_uri)
        self.session_factory = async_sessionmaker(self.engine, expire_on_commit=False)
        try:
            async with self.engine.begin() as connection:
                if require_migrations:
                    from alembic.config import Config
                    from alembic.migration import MigrationContext
                    from alembic.script import ScriptDirectory
                    config_path = Path(__file__).resolve().parent.parent / "alembic.ini"
                    expected = set(ScriptDirectory.from_config(Config(str(config_path))).get_heads())
                    actual = await connection.run_sync(lambda conn: set(MigrationContext.configure(conn).get_current_heads()))
                    if not expected or actual != expected:
                        raise RuntimeError("Campaign database schema is not at the required migration revision")
                else:
                    await connection.run_sync(Base.metadata.create_all)
        except BaseException:
            await self.engine.dispose()
            self.engine = None
            self.session_factory = None
            raise

    async def close(self) -> None:
        if self.engine:
            await self.engine.dispose()

    def _session(self) -> AsyncSession:
        if self.session_factory is None:
            raise RuntimeError("CampaignStore.initialize() must be called first")
        return self.session_factory()

    async def create_campaign(self, name: str, business_name: str) -> Campaign:
        campaign = Campaign(
            id=str(uuid4()),
            name=name,
            business_name=business_name,
            approved=False,
        )
        async with self._session() as session:
            session.add(campaign)
            await session.commit()
            await session.refresh(campaign)
            return campaign

    async def approve_campaign(self, campaign_id: str) -> Campaign | None:
        async with self._session() as session:
            campaign = await session.get(Campaign, campaign_id)
            if campaign is None:
                return None
            campaign.approved = True
            campaign.approved_at = utc_now()
            await session.commit()
            await session.refresh(campaign)
            return campaign

    async def get_campaign(self, campaign_id: str) -> Campaign | None:
        async with self._session() as session:
            return await session.get(Campaign, campaign_id)

    async def create_call(
        self,
        campaign_id: str,
        phone_number: str,
        seller_name: str | None,
    ) -> CallRecord:
        call = CallRecord(
            id=str(uuid4()),
            campaign_id=campaign_id,
            seller_name=seller_name,
            phone_number=phone_number,
            status="queued",
        )
        async with self._session() as session:
            campaign = await session.get(Campaign, campaign_id)
            if campaign is None:
                raise LookupError("Campaign not found")
            if not campaign.approved:
                raise PermissionError("Campaign has not been approved")
            session.add(call)
            await session.commit()
            await session.refresh(call)
            return call

    async def list_calls(self, campaign_id: str) -> list[CallRecord]:
        async with self._session() as session:
            result = await session.execute(
                select(CallRecord)
                .where(CallRecord.campaign_id == campaign_id)
                .order_by(CallRecord.created_at.desc())
            )
            return list(result.scalars().all())

    async def get_call(self, call_id: str) -> CallRecord | None:
        async with self._session() as session:
            return await session.get(CallRecord, call_id)

    async def claim_queued_call(self, call_id: str) -> CallRecord | None:
        """Atomically reserve one queued call for a future dial attempt."""
        async with self._session() as session:
            result = await session.execute(
                update(CallRecord)
                .where(CallRecord.id == call_id, CallRecord.status == "queued")
                .values(status="dialing", started_at=utc_now())
            )
            await session.commit()
            if result.rowcount != 1:
                return None
            return await session.get(CallRecord, call_id)

    async def claim_scheduled_call(self, call_id: str) -> CallRecord | None:
        """Reserve a due campaign call and its estimated budget atomically.

        A locked campaign row serializes dispatches and budget edits across workers.
        Reservations are retained for uncertain carrier outcomes.
        """
        from app.vendor_campaigns import (
            CallBudgetReservation, CampaignBudget, SellerCallDetails, VendorCampaign,
        )

        async with self._session() as session:
            call = await session.get(CallRecord, call_id)
            if call is None or call.status != "queued":
                return None
            # UPDATE acquires a write lock on SQLite as well as a row lock on Postgres.
            lock = await session.execute(
                update(VendorCampaign).where(
                    VendorCampaign.campaign_id == call.campaign_id,
                    VendorCampaign.enabled.is_(True),
                    VendorCampaign.scheduled_at <= utc_now(),
                ).values(enabled=VendorCampaign.enabled)
            )
            if lock.rowcount != 1:
                await session.rollback()
                return None
            details = await session.get(SellerCallDetails, call_id)
            if details and details.scheduled_at:
                scheduled = details.scheduled_at
                if scheduled.tzinfo is None:
                    scheduled = scheduled.replace(tzinfo=timezone.utc)
                if scheduled > utc_now():
                    await session.rollback()
                    return None
            budget = await session.get(CampaignBudget, call.campaign_id)
            if budget:
                reserved = await session.scalar(
                    select(func.coalesce(func.sum(CallBudgetReservation.amount_minor), 0))
                    .where(CallBudgetReservation.campaign_id == call.campaign_id)
                )
                # Previously started calls without reservations use the current rate.
                historical = await session.scalar(
                    select(func.count(CallRecord.id)).where(
                        CallRecord.campaign_id == call.campaign_id,
                        CallRecord.started_at.is_not(None),
                        ~select(CallBudgetReservation.call_id).where(
                            CallBudgetReservation.call_id == CallRecord.id
                        ).exists(),
                    )
                )
                spent = reserved + historical * budget.estimated_cost_per_call_minor
                if budget.budget_minor is not None and spent + budget.estimated_cost_per_call_minor > budget.budget_minor:
                    await session.rollback()
                    return None
            claimed = await session.execute(
                update(CallRecord).where(CallRecord.id == call_id, CallRecord.status == "queued")
                .values(status="dialing", started_at=utc_now())
            )
            if claimed.rowcount != 1:
                await session.rollback()
                return None
            if budget:
                session.add(CallBudgetReservation(call_id=call_id, campaign_id=call.campaign_id,
                            amount_minor=budget.estimated_cost_per_call_minor, currency=budget.currency))
            await session.commit()
            await session.refresh(call)
            return call

    async def bind_exotel_call(self, call_id: str, call_sid: str) -> CallRecord:
        """Associate a provider ID without overwriting a conflicting ID."""
        if not call_sid or len(call_sid) > 100:
            raise ValueError("Invalid Exotel call SID")
        async with self._session() as session:
            result = await session.execute(
                update(CallRecord)
                .where(CallRecord.id == call_id,
                       or_(CallRecord.exotel_call_sid == call_sid,
                           (CallRecord.exotel_call_sid.is_(None) & CallRecord.status.in_(("dialing", "dial_outcome_unknown", "answered")))))
                .values(exotel_call_sid=call_sid, status=case(
                    (CallRecord.status == "dial_outcome_unknown", "dialing"),
                    else_=CallRecord.status,
                ), error=case(
                    (CallRecord.status == "dial_outcome_unknown", None),
                    else_=CallRecord.error,
                ))
            )
            if result.rowcount != 1:
                await session.rollback()
                raise ValueError("Call not found or Exotel call SID conflicts")
            await session.commit()
            return await session.get(CallRecord, call_id)

    async def append_transcript(self, call_id: str, speaker: str, text: str) -> None:
        async with self._session() as session:
            await session.execute(update(CallRecord).where(CallRecord.id == call_id).values(transcript=CallRecord.transcript + f"{speaker}: {text}\n"))
            await session.commit()

    async def mark_dial_outcome_unknown(self, call_id: str) -> None:
        """Record uncertainty without overwriting a later update or bound SID."""
        async with self._session() as session:
            await session.execute(
                update(CallRecord)
                .where(CallRecord.id == call_id, CallRecord.status == "dialing", CallRecord.exotel_call_sid.is_(None))
                .values(status="dial_outcome_unknown", error="Exotel request outcome requires reconciliation")
            )
            await session.commit()

    async def flag_stale_unbound_calls(self, *, age: timedelta = timedelta(minutes=2)) -> int:
        """Hold stale requests for reconciliation; never automatically redial."""
        if age <= timedelta(0):
            raise ValueError("Age must be positive")
        async with self._session() as session:
            result = await session.execute(update(CallRecord).where(
                CallRecord.status == "dialing", CallRecord.exotel_call_sid.is_(None),
                CallRecord.started_at.is_not(None), CallRecord.started_at <= utc_now() - age,
            ).values(status="dial_outcome_unknown", error="Stale dial request requires carrier reconciliation"))
            await session.commit()
            return result.rowcount

    async def record_carrier_event(
        self, call_id: str, call_sid: str, *, status: str, stream_sid: str | None = None,
    ) -> CallRecord:
        """Apply a verified carrier event using our ID and the carrier's ID.

        This store method does not authenticate external events. Callers must do
        that before supplying an event, and must not derive call_id from a SID
        alone until provider SID uniqueness is enforced.
        """
        terminal = {"completed", "failed", "busy", "no-answer"}
        if status not in terminal | {"answered"}:
            raise ValueError("Unsupported carrier status")
        if not isinstance(call_sid, str) or not call_sid.strip() or len(call_sid) > 100:
            raise ValueError("Invalid Exotel call SID")
        if stream_sid is not None and (not isinstance(stream_sid, str) or not stream_sid.strip() or len(stream_sid) > 100):
            raise ValueError("Invalid stream SID")
        if stream_sid is not None and status != "answered":
            raise ValueError("Stream SID is only accepted with an answered event")

        active = ("dialing", "dial_outcome_unknown", "answered")
        allowed = (*active, status) if status in terminal else active
        conditions = [CallRecord.id == call_id, CallRecord.status.in_(allowed),
                      or_(CallRecord.exotel_call_sid.is_(None), CallRecord.exotel_call_sid == call_sid)]
        values = {"exotel_call_sid": call_sid, "status": status}
        if status == "answered":
            values["answered_at"] = func.coalesce(CallRecord.answered_at, utc_now())
            if stream_sid is not None:
                conditions.append(or_(CallRecord.stream_sid.is_(None), CallRecord.stream_sid == stream_sid))
                values["stream_sid"] = stream_sid
        else:
            values["completed_at"] = func.coalesce(CallRecord.completed_at, utc_now())

        async with self._session() as session:
            result = await session.execute(update(CallRecord).where(*conditions).values(**values))
            if result.rowcount != 1:
                await session.rollback()
                raise ValueError("Call not found, event out of order, or identifier conflicts")
            await session.commit()
            return await session.get(CallRecord, call_id)


def build_campaign_store() -> CampaignStore:
    """Build a local SQLite store or a deployment-specific async database URI."""
    uri = os.getenv("CAMPAIGN_DATABASE_URI")
    if is_production() and (not uri or not uri.startswith("postgresql+asyncpg://")):
        raise RuntimeError("Production requires CAMPAIGN_DATABASE_URI using postgresql+asyncpg")
    if uri:
        return CampaignStore(uri)

    relative_path = os.getenv("CAMPAIGN_DB_PATH", "data/campaigns.db")
    path = Path(relative_path)
    if not path.is_absolute():
        path = Path(__file__).resolve().parent.parent / path
    path.parent.mkdir(parents=True, exist_ok=True)
    return CampaignStore(f"sqlite+aiosqlite:///{path}")
