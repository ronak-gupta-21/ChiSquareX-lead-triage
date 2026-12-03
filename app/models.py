import uuid
from datetime import datetime, timezone
from sqlalchemy import Column, String, Float, Boolean, DateTime, Text, JSON
from app.database import Base


class Lead(Base):
    __tablename__ = "leads"

    id = Column(String, primary_key=True, default=lambda: str(uuid.uuid4()))
    external_id = Column(String, nullable=True, index=True)
    source = Column(String, nullable=False, default="unknown")
    raw_text = Column(Text, nullable=False)
    content_hash = Column(String, nullable=False, index=True)  # SHA-256 for deduplication

    # Final Triage Status: AUTO_QUALIFIED | NEEDS_REVIEW | APPROVED | REJECTED
    status = Column(String, nullable=False, index=True)
    routing_reason = Column(Text, nullable=False)

    # Structured Extracted Fields (stored as JSON + flat columns for easy editing/export)
    extracted = Column(JSON, nullable=False)
    enrichment = Column(JSON, nullable=False)

    # Outbound Webhook Audit Status
    webhook_status = Column(String, nullable=True)  # e.g., "200 OK", "FAILED: Timeout", "SKIPPED"
    webhook_response = Column(Text, nullable=True)

    # Execution Trace & Timestamps
    audit_trace = Column(JSON, nullable=False, default=list)
    created_at = Column(DateTime(timezone=True), default=lambda: datetime.now(timezone.utc))
    updated_at = Column(
        DateTime(timezone=True),
        default=lambda: datetime.now(timezone.utc),
        onupdate=lambda: datetime.now(timezone.utc),
    )


class AppSetting(Base):
    __tablename__ = "app_settings"

    key = Column(String, primary_key=True)
    value = Column(Text, nullable=True)