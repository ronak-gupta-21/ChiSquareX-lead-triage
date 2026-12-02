from datetime import datetime, timezone
from typing import Tuple
import httpx
from sqlalchemy.orm import Session
from app.models import Lead, AppSetting

WEBHOOK_SETTING_KEY = "outbound_webhook_url"


def get_webhook_url(db: Session) -> str | None:
    setting = db.query(AppSetting).filter(AppSetting.key == WEBHOOK_SETTING_KEY).first()
    return setting.value.strip() if setting and setting.value else None


def set_webhook_url(db: Session, url: str | None) -> str | None:
    cleaned = url.strip() if url else None
    setting = db.query(AppSetting).filter(AppSetting.key == WEBHOOK_SETTING_KEY).first()
    if setting:
        setting.value = cleaned
    else:
        setting = AppSetting(key=WEBHOOK_SETTING_KEY, value=cleaned)
        db.add(setting)
    db.commit()
    return cleaned


async def dispatch_outbound_webhook(lead: Lead, webhook_url: str | None) -> Tuple[str, str]:
    """
    Fires POST request with structured lead payload to configured outbound webhook URL.
    Returns (webhook_status, webhook_response_text).
    """
    if not webhook_url:
        return "SKIPPED", "No outbound webhook URL configured."

    payload = {
        "event": "lead.qualified",
        "timestamp": datetime.now(timezone.utc).isoformat(),
        "lead_id": lead.id,
        "external_id": lead.external_id,
        "source": lead.source,
        "status": lead.status,
        "extracted": lead.extracted,
        "enrichment": lead.enrichment,
        "routing_reason": lead.routing_reason,
    }

    try:
        async with httpx.AsyncClient(timeout=6.0) as client:
            resp = await client.post(webhook_url, json=payload)
            status_label = f"{resp.status_code} {'OK' if 200 <= resp.status_code < 300 else 'ERROR'}"
            return status_label, resp.text[:500]
    except httpx.TimeoutException:
        return "FAILED: Timeout", "Outbound webhook timed out after 6s."
    except Exception as exc:
        return f"FAILED: {type(exc).__name__}", str(exc)[:300]