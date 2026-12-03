from typing import List, Optional, Literal
from pydantic import BaseModel, Field, field_validator


class IngestRequest(BaseModel):
    source: Optional[str] = "api"
    raw_text: str
    external_id: Optional[str] = None

    @field_validator("raw_text")
    @classmethod
    def validate_raw_text(cls, v: str) -> str:
        if not isinstance(v, str) or not v.strip():
            raise ValueError("raw_text must be a non-empty string")
        return v.strip()


class ExtractedLead(BaseModel):
    contact_name: Optional[str] = None
    email: Optional[str] = None
    company_name: Optional[str] = None
    company_domain: Optional[str] = None
    intent: Literal["SALES", "PARTNERSHIP", "SUPPORT", "SPAM", "UNKNOWN"] = "UNKNOWN"
    urgency: Literal["HIGH", "MEDIUM", "LOW"] = "LOW"
    budget: Optional[str] = None
    summary: str = "No summary available."
    confidence_score: float = Field(default=0.0, ge=0.0, le=1.0)
    missing_fields: List[str] = Field(default_factory=list)


class EnrichmentResult(BaseModel):
    domain_valid: bool = False
    is_free_email: bool = False
    website_live: bool = False
    website_status_code: Optional[int] = None
    website_title: Optional[str] = None
    enrichment_errors: List[str] = Field(default_factory=list)


class LeadIngestResponse(BaseModel):
    lead_id: str
    status: Literal["AUTO_QUALIFIED", "NEEDS_REVIEW", "APPROVED", "REJECTED"]
    extracted: ExtractedLead
    enrichment: EnrichmentResult
    routing_reason: str
    is_duplicate: bool = False


class LeadUpdateRequest(BaseModel):
    contact_name: Optional[str] = None
    email: Optional[str] = None
    company_name: Optional[str] = None
    company_domain: Optional[str] = None
    intent: Literal["SALES", "PARTNERSHIP", "SUPPORT", "SPAM", "UNKNOWN"]
    urgency: Literal["HIGH", "MEDIUM", "LOW"]
    budget: Optional[str] = None
    summary: str
    action: Literal["APPROVE", "REJECT"]


class WebhookConfigRequest(BaseModel):
    webhook_url: Optional[str] = None