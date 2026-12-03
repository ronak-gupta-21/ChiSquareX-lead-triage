import asyncio
import csv
import hashlib
import io
import json
from datetime import datetime, timezone
from typing import Optional



from fastapi import FastAPI, Depends, File, HTTPException, Request, UploadFile
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse, StreamingResponse
from fastapi.templating import Jinja2Templates
from sqlalchemy.orm import Session

import sys
from pathlib import Path

# Ensure project root is in sys.path on Vercel serverless runtime
ROOT_DIR = Path(__file__).resolve().parent.parent
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

from app.database import Base, engine, get_db, SessionLocal
from app.models import Lead
from app.schemas import (
    ExtractedLead,
    EnrichmentResult,
    IngestRequest,
    LeadIngestResponse,
    LeadUpdateRequest,
    WebhookConfigRequest,
)
from app.services.llm import extract_lead_data
from app.services.enrichment import enrich_lead
from app.services.triage import route_lead
from app.services.webhook import (
    dispatch_outbound_webhook,
    get_webhook_url,
    set_webhook_url,
)

try:
    Base.metadata.create_all(bind=engine)
except Exception as e:
    print(f"DB startup warning: {e}")

app = FastAPI(title="ChiSquareX Lead Intake & Triage Pipeline")
templates = Jinja2Templates(directory=str(Path(__file__).resolve().parent / "templates"))

# Return clean 400 Bad Request (instead of FastAPI's default 422) for invalid /api/ingest payloads
@app.exception_handler(RequestValidationError)
async def validation_exception_handler(request: Request, exc: RequestValidationError):
    if request.url.path == "/api/ingest":
        return JSONResponse(
            status_code=400,
            content={
                "error": "Invalid request payload. 'raw_text' must be a non-empty string.",
                "details": exc.errors(),
            },
        )
    return JSONResponse(status_code=422, content={"detail": exc.errors()})


def _compute_content_hash(raw_text: str) -> str:
    normalized = " ".join(raw_text.strip().lower().split())
    return hashlib.sha256(normalized.encode("utf-8")).hexdigest()


async def process_single_lead(
    raw_text: str,
    source: str,
    external_id: Optional[str],
    db: Session,
) -> LeadIngestResponse:
    """
    Core end-to-end orchestration for a single lead:
    Deduplication -> LLM Extraction -> Live Enrichment -> Deterministic Triage -> Outbound Webhook -> DB Save.
    """
    trace = [
        {
            "step": "INGESTED",
            "timestamp": datetime.now(timezone.utc).isoformat(),
            "detail": f"Received from source='{source}'"
            + (f", external_id='{external_id}'" if external_id else ""),
        }
    ]

    content_hash = _compute_content_hash(raw_text)

    # Deduplication check: return existing lead if exact normalized text was already processed
    existing = (
        db.query(Lead)
        .filter(Lead.content_hash == content_hash)
        .order_by(Lead.created_at.desc())
        .first()
    )
    if existing:
        existing_trace = list(existing.audit_trace or [])
        existing_trace.append(
            {
                "step": "DEDUPLICATED",
                "timestamp": datetime.now(timezone.utc).isoformat(),
                "detail": f"Duplicate submission ignored (matched existing lead_id={existing.id}).",
            }
        )
        existing.audit_trace = existing_trace
        db.commit()

        return LeadIngestResponse(
            lead_id=existing.id,
            status=existing.status,
            extracted=ExtractedLead.model_validate(existing.extracted),
            enrichment=EnrichmentResult.model_validate(existing.enrichment),
            routing_reason=existing.routing_reason + " (Deduplicated existing record)",
            is_duplicate=True,
        )

    # 1. Structured LLM Extraction
    extracted, llm_logs = await extract_lead_data(raw_text, source)
    trace.append(
        {
            "step": "LLM_EXTRACTION",
            "timestamp": datetime.now(timezone.utc).isoformat(),
            "detail": " | ".join(llm_logs),
        }
    )

    # 2. Live External Enrichment (DNS/MX + HTTP <title>)
    enrichment = await enrich_lead(extracted)
    trace.append(
        {
            "step": "LIVE_ENRICHMENT",
            "timestamp": datetime.now(timezone.utc).isoformat(),
            "detail": (
                f"domain_valid={enrichment.domain_valid}, is_free_email={enrichment.is_free_email}, "
                f"website_live={enrichment.website_live}, status={enrichment.website_status_code}, "
                f"errors={enrichment.enrichment_errors}"
            ),
        }
    )

    # 3. Deterministic Triage Routing
    status, routing_reason = route_lead(extracted, enrichment)
    trace.append(
        {
            "step": "TRIAGE_ROUTING",
            "timestamp": datetime.now(timezone.utc).isoformat(),
            "detail": f"Assigned status={status}. Reason: {routing_reason}",
        }
    )

    # 4. Persist Lead
    lead = Lead(
        external_id=external_id,
        source=source or "api",
        raw_text=raw_text,
        content_hash=content_hash,
        status=status,
        routing_reason=routing_reason,
        extracted=extracted.model_dump(),
        enrichment=enrichment.model_dump(),
        audit_trace=trace,
    )
    db.add(lead)
    db.commit()
    db.refresh(lead)

    # 5. Fire Outbound Webhook if AUTO_QUALIFIED
    if status == "AUTO_QUALIFIED":
        webhook_url = get_webhook_url(db)
        wh_status, wh_resp = await dispatch_outbound_webhook(lead, webhook_url)
        lead.webhook_status = wh_status
        lead.webhook_response = wh_resp
        updated_trace = list(lead.audit_trace or [])
        updated_trace.append(
            {
                "step": "OUTBOUND_WEBHOOK",
                "timestamp": datetime.now(timezone.utc).isoformat(),
                "detail": f"Auto-dispatched webhook -> {wh_status}",
            }
        )
        lead.audit_trace = updated_trace
        db.commit()

    return LeadIngestResponse(
        lead_id=lead.id,
        status=lead.status,
        extracted=extracted,
        enrichment=enrichment,
        routing_reason=lead.routing_reason,
        is_duplicate=False,
    )


# -------------------- FRONTEND ROUTE (OPEN ACCESS, NO LOGIN) --------------------


@app.get("/")
def serve_dashboard(request: Request):
    return templates.TemplateResponse(request=request, name="index.html")


# -------------------- PUBLIC WEBHOOK & INGESTION ENDPOINTS --------------------


@app.post("/api/ingest", response_model=LeadIngestResponse, status_code=201)
async def ingest_lead(payload: IngestRequest, db: Session = Depends(get_db)):
    return await process_single_lead(
        raw_text=payload.raw_text,
        source=payload.source or "api",
        external_id=payload.external_id,
        db=db,
    )


@app.post("/api/ingest/csv")
async def ingest_csv(file: UploadFile = File(...)):
    if not file.filename or not file.filename.lower().endswith(".csv"):
        raise HTTPException(status_code=400, detail="Uploaded file must be a .csv file.")

    raw_bytes = await file.read()
    try:
        content = raw_bytes.decode("utf-8-sig")
    except UnicodeDecodeError:
        raise HTTPException(status_code=400, detail="CSV file must be UTF-8 encoded.")

    reader = csv.DictReader(io.StringIO(content))
    if not reader.fieldnames:
        raise HTTPException(status_code=400, detail="CSV file is empty or missing headers.")

    normalized_headers = {h.strip().lower() for h in reader.fieldnames if h}
    if not {"source", "raw_text"}.issubset(normalized_headers):
        raise HTTPException(
            status_code=400,
            detail=f"Missing required CSV headers: 'source' and 'raw_text'. Found: {reader.fieldnames}",
        )

    rows = list(reader)
    if len(rows) > 100:
        raise HTTPException(status_code=400, detail="Maximum 100 rows allowed per CSV upload.")

    # Controlled concurrency (max 3 concurrent pipeline runs) + pacing to protect free-tier LLM rate limits
    semaphore = asyncio.Semaphore(3)

    async def _process_row(idx: int, row: dict):
        # Normalize keys to lowercase
        clean_row = {(k.strip().lower() if k else ""): (v.strip() if v else "") for k, v in row.items()}
        raw_text = clean_row.get("raw_text", "")
        source = clean_row.get("source", "") or "csv"
        external_id = clean_row.get("external_id") or None

        if not raw_text:
            return {
                "row": idx + 2,  # 1-indexed + header row
                "external_id": external_id,
                "ok": False,
                "error": "Row skipped: 'raw_text' is empty.",
            }

        async with semaphore:
            # Small jitter delay to respect free-tier RPM limits on large batches
            await asyncio.sleep(0.35)
            row_db = SessionLocal()
            try:
                res = await process_single_lead(
                    raw_text=raw_text,
                    source=source,
                    external_id=external_id,
                    db=row_db,
                )
                return {
                    "row": idx + 2,
                    "external_id": external_id,
                    "ok": True,
                    "lead_id": res.lead_id,
                    "status": res.status,
                    "is_duplicate": res.is_duplicate,
                }
            except Exception as exc:
                return {
                    "row": idx + 2,
                    "external_id": external_id,
                    "ok": False,
                    "error": f"Processing error: {str(exc)[:150]}",
                }
            finally:
                row_db.close()

    results = await asyncio.gather(*[_process_row(i, r) for i, r in enumerate(rows)])
    succeeded = sum(1 for r in results if r["ok"])
    failed = len(results) - succeeded

    return {
        "total_rows": len(results),
        "succeeded": succeeded,
        "failed": failed,
        "results": results,
    }


# -------------------- DASHBOARD DATA, REVIEW & EXPORT ENDPOINTS --------------------


@app.get("/api/leads")
def list_leads(status: Optional[str] = None, db: Session = Depends(get_db)):
    query = db.query(Lead).order_by(Lead.created_at.desc())
    if status and status.upper() != "ALL":
        query = query.filter(Lead.status == status.upper())

    leads = query.all()
    return [
        {
            "id": l.id,
            "external_id": l.external_id,
            "source": l.source,
            "raw_text": l.raw_text,
            "status": l.status,
            "routing_reason": l.routing_reason,
            "extracted": l.extracted,
            "enrichment": l.enrichment,
            "webhook_status": l.webhook_status,
            "webhook_response": l.webhook_response,
            "audit_trace": l.audit_trace,
            "created_at": l.created_at.isoformat() if l.created_at else None,
        }
        for l in leads
    ]


@app.patch("/api/leads/{lead_id}/review")
async def review_lead(
    lead_id: str, payload: LeadUpdateRequest, db: Session = Depends(get_db)
):
    lead = db.query(Lead).filter(Lead.id == lead_id).first()
    if not lead:
        raise HTTPException(status_code=404, detail="Lead not found.")

    # Update extracted fields with reviewer edits
    updated_extracted = dict(lead.extracted or {})
    updated_extracted.update(
        {
            "contact_name": payload.contact_name,
            "email": payload.email,
            "company_name": payload.company_name,
            "company_domain": payload.company_domain,
            "intent": payload.intent,
            "urgency": payload.urgency,
            "budget": payload.budget,
            "summary": payload.summary,
        }
    )
    lead.extracted = updated_extracted

    trace = list(lead.audit_trace or [])

    if payload.action == "APPROVE":
        lead.status = "APPROVED"
        lead.routing_reason = "Manually reviewed and APPROVED by operator."
        trace.append(
            {
                "step": "HUMAN_REVIEW",
                "timestamp": datetime.now(timezone.utc).isoformat(),
                "detail": "Operator edited fields and clicked APPROVE.",
            }
        )
        db.commit()
        db.refresh(lead)

        webhook_url = get_webhook_url(db)
        wh_status, wh_resp = await dispatch_outbound_webhook(lead, webhook_url)
        lead.webhook_status = wh_status
        lead.webhook_response = wh_resp
        trace.append(
            {
                "step": "OUTBOUND_WEBHOOK",
                "timestamp": datetime.now(timezone.utc).isoformat(),
                "detail": f"Post-approval webhook -> {wh_status}",
            }
        )
    else:
        lead.status = "REJECTED"
        lead.routing_reason = "Manually reviewed and REJECTED by operator."
        trace.append(
            {
                "step": "HUMAN_REVIEW",
                "timestamp": datetime.now(timezone.utc).isoformat(),
                "detail": "Operator clicked REJECT.",
            }
        )

    lead.audit_trace = trace
    db.commit()
    return {"status": "ok", "lead_id": lead.id, "new_status": lead.status}


@app.post("/api/leads/{lead_id}/retry-webhook")
async def retry_webhook(lead_id: str, db: Session = Depends(get_db)):
    lead = db.query(Lead).filter(Lead.id == lead_id).first()
    if not lead:
        raise HTTPException(status_code=404, detail="Lead not found.")

    webhook_url = get_webhook_url(db)
    if not webhook_url:
        raise HTTPException(
            status_code=400, detail="No outbound webhook URL configured in settings."
        )

    wh_status, wh_resp = await dispatch_outbound_webhook(lead, webhook_url)
    lead.webhook_status = wh_status
    lead.webhook_response = wh_resp

    trace = list(lead.audit_trace or [])
    trace.append(
        {
            "step": "WEBHOOK_RETRY",
            "timestamp": datetime.now(timezone.utc).isoformat(),
            "detail": f"Manual webhook retry -> {wh_status}",
        }
    )
    lead.audit_trace = trace
    db.commit()
    return {"lead_id": lead.id, "webhook_status": wh_status, "webhook_response": wh_resp}


@app.get("/api/settings/webhook")
def read_webhook_setting(db: Session = Depends(get_db)):
    return {"webhook_url": get_webhook_url(db) or ""}


@app.post("/api/settings/webhook")
def save_webhook_setting(payload: WebhookConfigRequest, db: Session = Depends(get_db)):
    saved = set_webhook_url(db, payload.webhook_url)
    return {"webhook_url": saved or ""}


@app.get("/api/leads/export/csv")
def export_leads_csv(status: Optional[str] = None, db: Session = Depends(get_db)):
    query = db.query(Lead).order_by(Lead.created_at.desc())
    if status and status.upper() != "ALL":
        query = query.filter(Lead.status == status.upper())

    leads = query.all()
    output = io.StringIO()
    writer = csv.writer(output)
    writer.writerow(
        [
            "lead_id",
            "external_id",
            "created_at",
            "source",
            "status",
            "contact_name",
            "email",
            "company_name",
            "company_domain",
            "intent",
            "urgency",
            "budget",
            "confidence_score",
            "domain_valid",
            "is_free_email",
            "website_live",
            "routing_reason",
            "webhook_status",
            "summary",
        ]
    )

    for l in leads:
        ext = l.extracted or {}
        enr = l.enrichment or {}
        writer.writerow(
            [
                l.id,
                l.external_id or "",
                l.created_at.isoformat() if l.created_at else "",
                l.source,
                l.status,
                ext.get("contact_name") or "",
                ext.get("email") or "",
                ext.get("company_name") or "",
                ext.get("company_domain") or "",
                ext.get("intent") or "",
                ext.get("urgency") or "",
                ext.get("budget") or "",
                ext.get("confidence_score") or 0,
                enr.get("domain_valid"),
                enr.get("is_free_email"),
                enr.get("website_live"),
                l.routing_reason,
                l.webhook_status or "",
                ext.get("summary") or "",
            ]
        )

    output.seek(0)
    filename = f"leads_{(status or 'all').lower()}.csv"
    return StreamingResponse(
        iter([output.getvalue()]),
        media_type="text/csv",
        headers={"Content-Disposition": f"attachment; filename={filename}"},
    )