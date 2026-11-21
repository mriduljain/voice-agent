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

from google.auth.transport.requests import Request as GoogleRequest
from google.oauth2 import id_token

from fastapi import APIRouter, Depends, File, Header, HTTPException, Request, UploadFile
from fastapi.responses import Response
from pydantic import BaseModel, Field, field_validator
from sqlalchemy import DateTime, ForeignKey, Integer, String, Text, select
from sqlalchemy.orm import Mapped, mapped_column

from app.campaign_store import Base, CallRecord, Campaign, utc_now
from app.call_summaries import CallSummary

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


class SellerCallDetails(Base):
    __tablename__ = "seller_call_details"
    call_id: Mapped[str] = mapped_column(ForeignKey("call_records.id"), primary_key=True)
    scheduled_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    details_json: Mapped[str] = mapped_column(Text, default="{}")


def vendor(authorization: str = Header(default="")) -> str:
    """Map administrator-provisioned bearer tokens to vendor IDs, fail closed."""
    token = authorization.removeprefix("Bearer ") if authorization.startswith("Bearer ") else ""
    client_id = os.getenv("GOOGLE_SIGNIN_CLIENT_ID", "")
    if token and client_id:
        try:
            claims = id_token.verify_oauth2_token(token, GoogleRequest(), client_id)
            subjects = json.loads(os.getenv("VENDOR_GOOGLE_USERS", "{}"))
            subject = claims.get("sub")
            if isinstance(subjects, dict) and isinstance(subject, str):
                vendor_id = subjects.get(subject)
                if isinstance(vendor_id, str) and vendor_id:
                    return vendor_id
        except Exception:
            pass
    try:
        credentials = json.loads(os.getenv("VENDOR_API_KEYS", "{}"))
    except (ValueError, TypeError):
        credentials = {}
    if token and isinstance(credentials, dict):
        for vendor_id, key in credentials.items():
            if isinstance(vendor_id, str) and vendor_id and isinstance(key, str) and key and hmac.compare_digest(token, key):
                return vendor_id
    raise HTTPException(401, "Invalid vendor credentials", headers={"WWW-Authenticate": "Bearer"})


@router.get("/auth/config")
def auth_config():
    return {"google_client_id": os.getenv("GOOGLE_SIGNIN_CLIENT_ID", "")}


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


@router.post("/campaigns", status_code=201)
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


@router.put("/campaigns/{campaign_id}")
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


@router.post("/campaigns/{campaign_id}/sellers")
async def import_sellers(campaign_id: str, payload: ImportSellers, request: Request, vendor_id: str = Depends(vendor)):
    return await add_sellers(request, campaign_id, vendor_id, payload.sellers)


@router.post("/campaigns/{campaign_id}/sellers/csv")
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


@router.post("/campaigns/{campaign_id}/schedule")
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


@router.post("/campaigns/{campaign_id}/run")
async def run_campaign(campaign_id: str, request: Request, vendor_id: str = Depends(vendor)):
    return await schedule(campaign_id, Schedule(scheduled_at=utc_now()), request, vendor_id)


@router.post("/campaigns/{campaign_id}/pause")
async def pause(campaign_id: str, request: Request, vendor_id: str = Depends(vendor)):
    await owned(request, vendor_id, campaign_id)
    async with store(request)._session() as session:
        settings = await session.get(VendorCampaign, campaign_id)
        settings.enabled = False
        await session.commit()
    return {"paused": True}


@router.put("/campaigns/{campaign_id}/budget")
async def update_budget(campaign_id: str, payload: BudgetInput, request: Request, vendor_id: str = Depends(vendor)):
    await owned(request, vendor_id, campaign_id)
    async with store(request)._session() as session:
        budget = await session.get(CampaignBudget, campaign_id)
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
    if budget is None:
        return {"configured": False, "actual_charges_available": False}
    attempts = sum(call.started_at is not None for call in records)
    estimate = attempts * budget.estimated_cost_per_call_minor
    return {"configured": True, "currency": budget.currency, "estimated_cost_per_call_minor": budget.estimated_cost_per_call_minor, "budget_minor": budget.budget_minor, "estimated_spend_minor": estimate, "attempted_calls": attempts, "remaining_budget_minor": max(0, budget.budget_minor - estimate) if budget.budget_minor is not None else None, "limit_enforced": False, "actual_charges_available": False}


@router.get("/campaigns/{campaign_id}/calls")
async def calls(campaign_id: str, request: Request, vendor_id: str = Depends(vendor)):
    await owned(request, vendor_id, campaign_id)
    records = await store(request).list_calls(campaign_id)
    async with store(request)._session() as session:
        summaries = (await session.execute(select(CallSummary).where(CallSummary.call_id.in_([record.id for record in records])))).scalars().all()
        details = (await session.execute(select(SellerCallDetails).where(SellerCallDetails.call_id.in_([record.id for record in records])))).scalars().all()
        budget = await session.get(CampaignBudget, campaign_id)
    by_call = {summary.call_id: summary.summary for summary in summaries}
    detail_by_call = {item.call_id: item for item in details}
    return {"metrics": dict(Counter(record.status for record in records)), "calls": [{**call_json(record), "summary": by_call.get(record.id), "scheduled_at": detail_by_call[record.id].scheduled_at.isoformat() if record.id in detail_by_call and detail_by_call[record.id].scheduled_at else None, "details": json.loads(detail_by_call[record.id].details_json) if record.id in detail_by_call else {}, "estimated_charge_minor": (budget.estimated_cost_per_call_minor if record.started_at else 0) if budget else None, "currency": budget.currency if budget else None} for record in records]}


@router.get("/campaigns/{campaign_id}/report.csv")
async def report(campaign_id: str, request: Request, vendor_id: str = Depends(vendor)):
    data = await calls(campaign_id, request, vendor_id)
    fields = ["id", "seller_name", "phone_number", "status", "outcome", "transcript", "summary", "scheduled_at", "details", "estimated_charge_minor", "currency", "error", "created_at", "started_at", "answered_at", "completed_at"]
    output = io.StringIO(newline="")
    writer = csv.DictWriter(output, fieldnames=fields)
    writer.writeheader()
    for row in data["calls"]:
        writer.writerow({key: ("'" + value if isinstance(value, str) and value.lstrip().startswith(("=", "+", "-", "@")) else value) for key, value in row.items()})
    return Response(output.getvalue(), media_type="text/csv", headers={"Content-Disposition": f'attachment; filename="campaign-{campaign_id}.csv"'})
