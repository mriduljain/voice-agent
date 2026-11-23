"""Vendor-scoped campaign management and reporting."""
from __future__ import annotations

import csv
import hmac
import io
import json
import os
import zipfile

from openpyxl import load_workbook
from collections import Counter
from datetime import datetime, timezone
from uuid import uuid4
from typing import Literal

from google.auth.transport.requests import Request as GoogleRequest
from google.oauth2 import id_token

from fastapi import APIRouter, Depends, File, Header, HTTPException, Request, UploadFile
from fastapi.responses import Response
from pydantic import BaseModel, Field, field_validator
from sqlalchemy import DateTime, ForeignKey, Integer, String, Text, select, update
from sqlalchemy.orm import Mapped, mapped_column

from app.campaign_store import Base, CallRecord, Campaign, utc_now
from app.call_summaries import CallSummary, SummaryJob
from app.production_routes import is_production

router = APIRouter(prefix="/vendor", tags=["vendor campaigns"])


class VendorCampaign(Base):
    __tablename__ = "vendor_campaigns"
    campaign_id: Mapped[str] = mapped_column(ForeignKey("campaigns.id"), primary_key=True)
    vendor_id: Mapped[str] = mapped_column(String(200), index=True)
    prompt: Mapped[str] = mapped_column(Text, default="")
    business_info: Mapped[str] = mapped_column(Text, default="")
    scheduled_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    enabled: Mapped[bool] = mapped_column(default=False)



class CampaignBudget(Base):
    __tablename__ = "campaign_budgets"
    campaign_id: Mapped[str] = mapped_column(ForeignKey("campaigns.id"), primary_key=True)
    currency: Mapped[str] = mapped_column(String(3), default="INR")
    estimated_cost_per_call_minor: Mapped[int] = mapped_column(Integer, default=0)
    budget_minor: Mapped[int | None] = mapped_column(Integer, nullable=True)


class CallBudgetReservation(Base):
    __tablename__ = "call_budget_reservations"
    call_id: Mapped[str] = mapped_column(ForeignKey("call_records.id"), primary_key=True)
    campaign_id: Mapped[str] = mapped_column(ForeignKey("campaigns.id"), index=True)
    amount_minor: Mapped[int] = mapped_column(Integer, nullable=False)
    currency: Mapped[str] = mapped_column(String(3), nullable=False)


class CallReconciliation(Base):
    __tablename__ = "call_reconciliations"
    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    call_id: Mapped[str] = mapped_column(ForeignKey("call_records.id"), index=True)
    vendor_id: Mapped[str] = mapped_column(String(200), nullable=False)
    resolution: Mapped[str] = mapped_column(String(32), nullable=False)
    evidence: Mapped[str] = mapped_column(Text, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now)


class CallReconciliationActor(Base):
    __tablename__ = "call_reconciliation_actors"
    reconciliation_id: Mapped[str] = mapped_column(ForeignKey("call_reconciliations.id"), primary_key=True)
    actor_id: Mapped[str] = mapped_column(String(255), nullable=False)


class SellerCallDetails(Base):
    __tablename__ = "seller_call_details"
    call_id: Mapped[str] = mapped_column(ForeignKey("call_records.id"), primary_key=True)
    scheduled_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    details_json: Mapped[str] = mapped_column(Text, default="{}")


def resolve_identity(authorization: str) -> tuple[str, str, str]:
    """Return broker, actor and role from verified Google identity or a local key."""
    token = authorization.removeprefix("Bearer ") if authorization.startswith("Bearer ") else ""
    client_id = os.getenv("GOOGLE_SIGNIN_CLIENT_ID", "")
    if token and client_id:
        try:
            claims = id_token.verify_oauth2_token(token, GoogleRequest(), client_id)
            subjects = json.loads(os.getenv("VENDOR_GOOGLE_USERS", "{}"))
            subject = claims.get("sub")
            entry = subjects.get(subject) if isinstance(subjects, dict) and isinstance(subject, str) else None
            if isinstance(entry, str) and entry and not is_production():
                return entry, f"google:{subject}", "admin"
            if isinstance(entry, dict):
                vendor_id, role = entry.get("vendor_id"), entry.get("role")
                if isinstance(vendor_id, str) and vendor_id and role in ("admin", "operator", "viewer"):
                    return vendor_id, f"google:{subject}", role
        except Exception:
            pass
    if is_production():
        raise HTTPException(401, "Invalid vendor credentials", headers={"WWW-Authenticate": "Bearer"})
    try:
        credentials = json.loads(os.getenv("VENDOR_API_KEYS", "{}"))
    except (ValueError, TypeError):
        credentials = {}
    if token and isinstance(credentials, dict):
        for vendor_id, key in credentials.items():
            if isinstance(vendor_id, str) and vendor_id and isinstance(key, str) and key and hmac.compare_digest(token, key):
                return vendor_id, "shared-api-key", "admin"
    raise HTTPException(401, "Invalid vendor credentials", headers={"WWW-Authenticate": "Bearer"})


def vendor(authorization: str = Header(default="")) -> str:
    return resolve_identity(authorization)[0]


def require_operator(authorization: str = Header(default="")) -> tuple[str, str, str]:
    identity = resolve_identity(authorization)
    if identity[2] not in ("admin", "operator"):
        raise HTTPException(403, "Campaign management permission required")
    return identity


def require_admin(authorization: str = Header(default="")) -> tuple[str, str, str]:
    identity = resolve_identity(authorization)
    if identity[2] != "admin":
        raise HTTPException(403, "Broker administrator permission required")
    return identity


@router.get("/auth/config")
def auth_config(request: Request = None):
    return {"google_client_id": os.getenv("GOOGLE_SIGNIN_CLIENT_ID", ""), "local_keys_allowed": not is_production(), "simulation": bool(request and getattr(request.app.state, "simulation_mode", False))}


@router.get("/me")
def current_user(authorization: str = Header(default="")):
    vendor_id, actor_id, role = resolve_identity(authorization)
    return {"vendor_id": vendor_id, "actor_id": actor_id, "role": role}


class CampaignInput(BaseModel):
    name: str = Field(min_length=1, max_length=200)
    business_name: str = Field(min_length=1, max_length=200)
    prompt: str = Field(default="", max_length=10000)
    business_info: str = Field(default="", max_length=30000)


class Seller(BaseModel):
    phone_number: str = Field(pattern=r"^\+[1-9][0-9]{6,14}$")
    seller_name: str | None = Field(default=None, max_length=200)
    scheduled_at: datetime | None = None
    details: dict[str, str] = Field(default_factory=dict)

    @field_validator("scheduled_at")
    @classmethod
    def require_timezone(cls, value):
        if value is not None and (value.tzinfo is None or value.utcoffset() is None):
            raise ValueError("scheduled_at requires a timezone offset")
        return value.astimezone(timezone.utc) if value else None

    @field_validator("details")
    @classmethod
    def limit_details(cls, value):
        if len(value) > 30 or len(json.dumps(value)) > 10000:
            raise ValueError("seller details are too large")
        return value


class ImportSellers(BaseModel):
    sellers: list[Seller] = Field(min_length=1, max_length=10000)


class BudgetInput(BaseModel):
    currency: str = Field(default="INR", pattern=r"^[A-Z]{3}$")
    estimated_cost_per_call_minor: int = Field(ge=0, le=100000000)
    budget_minor: int | None = Field(default=None, ge=0, le=1000000000)


class ReconcileInput(BaseModel):
    resolution: Literal["no_call_created", "completed", "failed", "busy", "no-answer"]
    carrier_sid: str | None = Field(default=None, min_length=1, max_length=100)
    evidence: str = Field(min_length=10, max_length=1000)

    @field_validator("evidence")
    @classmethod
    def evidence_not_blank(cls, value):
        if len(value.strip()) < 10:
            raise ValueError("Describe the carrier evidence")
        return value.strip()


class Schedule(BaseModel):
    scheduled_at: datetime


def store(request: Request):
    return request.app.state.campaign_store


async def owned(request: Request, vendor_id: str, campaign_id: str):
    async with store(request)._session() as session:
        result = await session.execute(select(Campaign, VendorCampaign).join(VendorCampaign).where(Campaign.id == campaign_id, VendorCampaign.vendor_id == vendor_id))
        row = result.first()
        if row is None:
            raise HTTPException(404, "Campaign not found")
        return row


def campaign_json(campaign, settings):
    return {"id": campaign.id, "name": campaign.name, "business_name": campaign.business_name, "approved": campaign.approved, "prompt": settings.prompt, "business_info": settings.business_info, "scheduled_at": settings.scheduled_at.isoformat() if settings.scheduled_at else None, "enabled": settings.enabled}


def call_json(call):
    return {key: (value.isoformat() if isinstance(value, datetime) else value) for key in ("id", "seller_name", "phone_number", "status", "outcome", "transcript", "error", "created_at", "started_at", "answered_at", "completed_at") for value in [getattr(call, key)]}


@router.get("/campaigns")
async def list_campaigns(request: Request, vendor_id: str = Depends(vendor)):
    async with store(request)._session() as session:
        result = await session.execute(select(Campaign, VendorCampaign).join(VendorCampaign).where(VendorCampaign.vendor_id == vendor_id).order_by(Campaign.created_at.desc()))
        return [campaign_json(*row) for row in result.all()]


@router.post("/campaigns", status_code=201, dependencies=[Depends(require_operator)])
async def create_campaign(payload: CampaignInput, request: Request, vendor_id: str = Depends(vendor)):
    campaign = Campaign(id=str(uuid4()), name=payload.name, business_name=payload.business_name, approved=False)
    settings = VendorCampaign(campaign_id=campaign.id, vendor_id=vendor_id, prompt=payload.prompt, business_info=payload.business_info, enabled=False)
    async with store(request)._session() as session:
        session.add(campaign)
        await session.flush()
        session.add(settings)
        await session.commit()
    return campaign_json(campaign, settings)


@router.get("/campaigns/{campaign_id}")
async def get_campaign(campaign_id: str, request: Request, vendor_id: str = Depends(vendor)):
    return campaign_json(*(await owned(request, vendor_id, campaign_id)))


@router.put("/campaigns/{campaign_id}", dependencies=[Depends(require_operator)])
async def update_campaign(campaign_id: str, payload: CampaignInput, request: Request, vendor_id: str = Depends(vendor)):
    await owned(request, vendor_id, campaign_id)
    async with store(request)._session() as session:
        campaign = await session.get(Campaign, campaign_id)
        settings = await session.get(VendorCampaign, campaign_id)
        if settings.enabled:
            raise HTTPException(409, "Campaign is running or scheduled")
        campaign.name, campaign.business_name = payload.name, payload.business_name
        settings.prompt, settings.business_info = payload.prompt, payload.business_info
        await session.commit()
        return campaign_json(campaign, settings)


async def add_sellers(request, campaign_id, vendor_id, sellers):
    await owned(request, vendor_id, campaign_id)
    async with store(request)._session() as session:
        settings = await session.get(VendorCampaign, campaign_id)
        if settings.enabled:
            raise HTTPException(409, "Campaign is running or scheduled")
        for seller in sellers:
            call_id = str(uuid4())
            session.add(CallRecord(id=call_id, campaign_id=campaign_id, phone_number=seller.phone_number, seller_name=seller.seller_name, status="queued"))
            await session.flush()
            session.add(SellerCallDetails(call_id=call_id, scheduled_at=seller.scheduled_at, details_json=json.dumps(seller.details)))
        await session.commit()
    return {"imported": len(sellers)}


@router.post("/campaigns/{campaign_id}/sellers", dependencies=[Depends(require_operator)])
async def import_sellers(campaign_id: str, payload: ImportSellers, request: Request, vendor_id: str = Depends(vendor)):
    return await add_sellers(request, campaign_id, vendor_id, payload.sellers)


@router.post("/campaigns/{campaign_id}/sellers/csv", dependencies=[Depends(require_operator)])
async def import_csv(campaign_id: str, request: Request, file: UploadFile = File(...), vendor_id: str = Depends(vendor)):
    await owned(request, vendor_id, campaign_id)
    raw = await file.read(2_000_001)
    if len(raw) > 2_000_000:
        raise HTTPException(413, "CSV exceeds 2 MB")
    try:
        if (file.filename or "").lower().endswith(".xlsx"):
            with zipfile.ZipFile(io.BytesIO(raw)) as archive:
                if sum(item.file_size for item in archive.infolist()) > 20_000_000:
                    raise ValueError("Spreadsheet exceeds decompressed size limit")
            workbook = load_workbook(io.BytesIO(raw), read_only=True, data_only=True)
            try:
                values = workbook.active.iter_rows(values_only=True)
                headers = next(values, ())
                if not headers or "phone_number" not in headers:
                    raise ValueError("Spreadsheet requires a phone_number header")
                rows = []
                for values_row in values:
                    if len(rows) >= 10000:
                        raise ValueError("At most 10000 sellers may be imported")
                    rows.append({str(k): str(v) if v is not None else "" for k, v in zip(headers, values_row) if k is not None})
            finally:
                workbook.close()
        else:
            if (file.filename or "").lower().endswith(".xls"):
                raise ValueError("Legacy XLS is not supported; save as XLSX or CSV")
            reader = csv.DictReader(io.StringIO(raw.decode("utf-8-sig")))
            if not reader.fieldnames or "phone_number" not in reader.fieldnames:
                raise ValueError("CSV requires a phone_number header")
            rows = list(reader)
        payload = ImportSellers(sellers=[Seller(phone_number=(r.get("phone_number") or "").strip(), seller_name=(r.get("seller_name") or "").strip() or None, scheduled_at=(r.get("scheduled_at") or "").strip() or None, details={k: v.strip() for k, v in r.items() if k and k not in ("phone_number", "seller_name", "scheduled_at") and isinstance(v, str) and v.strip()}) for r in rows])
    except (ValueError, UnicodeError, csv.Error, zipfile.BadZipFile) as exc:
        raise HTTPException(422, f"Invalid CSV: {exc}") from exc
    return await add_sellers(request, campaign_id, vendor_id, payload.sellers)


@router.post("/campaigns/{campaign_id}/schedule", dependencies=[Depends(require_operator)])
async def schedule(campaign_id: str, payload: Schedule, request: Request, vendor_id: str = Depends(vendor)):
    await owned(request, vendor_id, campaign_id)
    if payload.scheduled_at.tzinfo is None or payload.scheduled_at.utcoffset() is None:
        raise HTTPException(422, "Schedule requires a timezone offset")
    if not all(getattr(request.app.state, key, None) for key in ("outbound_call_service", "exotel_callback_verifier", "exotel_stream_verifier")):
        raise HTTPException(503, "Outbound calling and carrier verification must be configured")
    async with store(request)._session() as session:
        campaign = await session.get(Campaign, campaign_id)
        settings = await session.get(VendorCampaign, campaign_id)
        if settings.enabled:
            raise HTTPException(409, "Campaign is already running or scheduled")
        campaign.approved = True
        campaign.approved_at = utc_now()
        settings.scheduled_at = payload.scheduled_at.astimezone(timezone.utc)
        settings.enabled = True
        await session.commit()
        return campaign_json(campaign, settings)


@router.post("/campaigns/{campaign_id}/run", dependencies=[Depends(require_operator)])
async def run_campaign(campaign_id: str, request: Request, vendor_id: str = Depends(vendor)):
    return await schedule(campaign_id, Schedule(scheduled_at=utc_now()), request, vendor_id)


@router.post("/campaigns/{campaign_id}/pause", dependencies=[Depends(require_operator)])
async def pause(campaign_id: str, request: Request, vendor_id: str = Depends(vendor)):
    await owned(request, vendor_id, campaign_id)
    async with store(request)._session() as session:
        settings = await session.get(VendorCampaign, campaign_id)
        settings.enabled = False
        await session.commit()
    return {"paused": True}


@router.put("/campaigns/{campaign_id}/budget", dependencies=[Depends(require_admin)])
async def update_budget(campaign_id: str, payload: BudgetInput, request: Request, vendor_id: str = Depends(vendor)):
    await owned(request, vendor_id, campaign_id)
    async with store(request)._session() as session:
        await session.execute(update(VendorCampaign).where(VendorCampaign.campaign_id == campaign_id).values(enabled=VendorCampaign.enabled))
        budget = await session.get(CampaignBudget, campaign_id)
        if budget is not None and budget.currency != payload.currency:
            reservations = await session.scalar(select(CallBudgetReservation.call_id).where(CallBudgetReservation.campaign_id == campaign_id).limit(1))
            if reservations:
                raise HTTPException(409, "Currency cannot change after a call is reserved")
        if budget is None:
            budget = CampaignBudget(campaign_id=campaign_id)
            session.add(budget)
        budget.currency = payload.currency
        budget.estimated_cost_per_call_minor = payload.estimated_cost_per_call_minor
        budget.budget_minor = payload.budget_minor
        await session.commit()
    return await budget_report(campaign_id, request, vendor_id)


@router.get("/campaigns/{campaign_id}/budget")
async def budget_report(campaign_id: str, request: Request, vendor_id: str = Depends(vendor)):
    await owned(request, vendor_id, campaign_id)
    records = await store(request).list_calls(campaign_id)
    async with store(request)._session() as session:
        budget = await session.get(CampaignBudget, campaign_id)
        reservations = (await session.execute(select(CallBudgetReservation).where(CallBudgetReservation.campaign_id == campaign_id))).scalars().all()
    if budget is None:
        return {"configured": False, "actual_charges_available": False}
    attempts = sum(call.started_at is not None for call in records)
    reserved_ids = {item.call_id for item in reservations}
    estimate = sum(item.amount_minor for item in reservations) + sum(
        budget.estimated_cost_per_call_minor for call in records
        if call.started_at is not None and call.id not in reserved_ids
    )
    return {"configured": True, "currency": budget.currency, "estimated_cost_per_call_minor": budget.estimated_cost_per_call_minor, "budget_minor": budget.budget_minor, "estimated_spend_minor": estimate, "attempted_calls": attempts, "remaining_budget_minor": max(0, budget.budget_minor - estimate) if budget.budget_minor is not None else None, "limit_enforced": True, "actual_charges_available": False}


@router.post("/campaigns/{campaign_id}/calls/{call_id}/reconcile")
async def reconcile_call(campaign_id: str, call_id: str, payload: ReconcileInput, request: Request, vendor_id: str = Depends(vendor), identity: tuple[str, str, str] = Depends(require_operator)):
    """Record an operator's carrier finding without automatically redialing."""
    await owned(request, vendor_id, campaign_id)
    if payload.resolution == "no_call_created" and payload.carrier_sid:
        raise HTTPException(422, "A call SID is not valid when no call was created")
    if payload.resolution != "no_call_created" and (not payload.carrier_sid or not payload.carrier_sid.strip()):
        raise HTTPException(422, "Carrier SID is required for a carrier call")
    async with store(request)._session() as session:
        result = await session.execute(update(CallRecord).where(
            CallRecord.id == call_id, CallRecord.campaign_id == campaign_id,
            CallRecord.status == "dial_outcome_unknown", CallRecord.exotel_call_sid.is_(None),
        ).values(status="failed" if payload.resolution == "no_call_created" else payload.resolution,
                 exotel_call_sid=payload.carrier_sid.strip() if payload.carrier_sid else None,
                 completed_at=utc_now(), error="Manually reconciled; see reconciliation record"))
        if result.rowcount != 1:
            await session.rollback()
            raise HTTPException(409, "Call is not an unresolved dial outcome")
        reconciliation_id = str(uuid4())
        session.add(CallReconciliation(id=reconciliation_id, call_id=call_id, vendor_id=vendor_id,
                    resolution=payload.resolution, evidence=payload.evidence))
        await session.flush()
        session.add(CallReconciliationActor(reconciliation_id=reconciliation_id, actor_id=identity[1]))
        await session.commit()
    return {"status": "reconciled", "resolution": payload.resolution}


@router.get("/campaigns/{campaign_id}/calls/{call_id}/reconciliations")
async def list_reconciliations(campaign_id: str, call_id: str, request: Request, vendor_id: str = Depends(vendor)):
    await owned(request, vendor_id, campaign_id)
    async with store(request)._session() as session:
        call = await session.get(CallRecord, call_id)
        if call is None or call.campaign_id != campaign_id:
            raise HTTPException(404, "Call not found")
        rows = (await session.execute(select(CallReconciliation).where(CallReconciliation.call_id == call_id).order_by(CallReconciliation.created_at))).scalars().all()
        actors = (await session.execute(select(CallReconciliationActor).where(CallReconciliationActor.reconciliation_id.in_([row.id for row in rows])))).scalars().all()
        by_id = {actor.reconciliation_id: actor.actor_id for actor in actors}
        return [{"resolution": row.resolution, "evidence": row.evidence, "vendor_id": row.vendor_id, "actor_id": by_id.get(row.id), "created_at": row.created_at.isoformat()} for row in rows]


@router.post("/campaigns/{campaign_id}/calls/{call_id}/summary/retry", dependencies=[Depends(require_operator)])
async def retry_summary(campaign_id: str, call_id: str, request: Request, vendor_id: str = Depends(vendor)):
    await owned(request, vendor_id, campaign_id)
    async with store(request)._session() as session:
        call = await session.get(CallRecord, call_id)
        if call is None or call.campaign_id != campaign_id:
            raise HTTPException(404, "Call not found")
        job = await session.get(SummaryJob, call_id)
        if job is None or job.status != "failed":
            raise HTTPException(409, "Only failed summaries can be retried")
        job.status, job.attempts, job.next_attempt_at = "pending", 0, utc_now()
        await session.commit()
    return {"status": "pending"}


@router.get("/campaigns/{campaign_id}/calls")
async def calls(campaign_id: str, request: Request, vendor_id: str = Depends(vendor)):
    await owned(request, vendor_id, campaign_id)
    records = await store(request).list_calls(campaign_id)
    async with store(request)._session() as session:
        summaries = (await session.execute(select(CallSummary).where(CallSummary.call_id.in_([record.id for record in records])))).scalars().all()
        summary_jobs = (await session.execute(select(SummaryJob).where(SummaryJob.call_id.in_([record.id for record in records])))).scalars().all()
        details = (await session.execute(select(SellerCallDetails).where(SellerCallDetails.call_id.in_([record.id for record in records])))).scalars().all()
        budget = await session.get(CampaignBudget, campaign_id)
        reservations = (await session.execute(select(CallBudgetReservation).where(CallBudgetReservation.campaign_id == campaign_id))).scalars().all()
    reservation_by_call = {item.call_id: item for item in reservations}
    summary_status = {job.call_id: ("not_configured" if job.status == "pending" and not os.getenv("CALL_SUMMARY_MODEL") else job.status) for job in summary_jobs}
    by_call = {summary.call_id: summary.summary for summary in summaries}
    detail_by_call = {item.call_id: item for item in details}
    return {"metrics": dict(Counter(record.status for record in records)), "calls": [{**call_json(record), "summary": by_call.get(record.id), "summary_status": summary_status.get(record.id, "completed" if record.id in by_call else "unavailable"), "scheduled_at": detail_by_call[record.id].scheduled_at.isoformat() if record.id in detail_by_call and detail_by_call[record.id].scheduled_at else None, "details": json.loads(detail_by_call[record.id].details_json) if record.id in detail_by_call else {}, "estimated_charge_minor": reservation_by_call[record.id].amount_minor if record.id in reservation_by_call else ((budget.estimated_cost_per_call_minor if record.started_at else 0) if budget else None), "currency": reservation_by_call[record.id].currency if record.id in reservation_by_call else (budget.currency if budget else None)} for record in records]}


@router.get("/campaigns/{campaign_id}/report.csv")
async def report(campaign_id: str, request: Request, vendor_id: str = Depends(vendor)):
    data = await calls(campaign_id, request, vendor_id)
    fields = ["id", "seller_name", "phone_number", "status", "outcome", "transcript", "summary", "summary_status", "scheduled_at", "details", "estimated_charge_minor", "currency", "error", "created_at", "started_at", "answered_at", "completed_at"]
    output = io.StringIO(newline="")
    writer = csv.DictWriter(output, fieldnames=fields)
    writer.writeheader()
    for row in data["calls"]:
        writer.writerow({key: ("'" + value if isinstance(value, str) and value.lstrip().startswith(("=", "+", "-", "@")) else value) for key, value in row.items()})
    return Response(output.getvalue(), media_type="text/csv", headers={"Content-Disposition": f'attachment; filename="campaign-{campaign_id}.csv"'})
