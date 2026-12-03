from typing import Tuple
from app.schemas import ExtractedLead, EnrichmentResult


def route_lead(
    extracted: ExtractedLead, enrichment: EnrichmentResult
) -> Tuple[str, str]:
    """
    Deterministic triage routing logic (no LLM decision-making).
    Returns (status, routing_reason).
    """
    # 1. REJECTED: SPAM or non-actionable gibberish
    if extracted.intent == "SPAM":
        return "REJECTED", "Classified as SPAM or unsolicited/non-actionable message."

    if extracted.intent == "UNKNOWN" and extracted.confidence_score < 0.4 and not extracted.email and not (extracted.summary or "").startswith("Automated extraction failed") and "Automated extraction failed" not in (extracted.summary or ""):
        return "REJECTED", "No actionable business request or contact details detected."

    # Check presence of contact info
    has_contact = bool(extracted.email or extracted.contact_name)

    # Check business domain verification (non-free valid MX OR live company website)
    has_verified_business = (
        (bool(extracted.email) and enrichment.domain_valid and not enrichment.is_free_email)
        or enrichment.website_live
    )

    # 2. AUTO_QUALIFIED: High-confidence SALES/PARTNERSHIP with verified business footprint
    if (
        extracted.intent in {"SALES", "PARTNERSHIP"}
        and extracted.confidence_score >= 0.75
        and has_contact
        and has_verified_business
    ):
        return (
            "AUTO_QUALIFIED",
            f"High-confidence {extracted.intent} lead ({extracted.confidence_score:.2f}) with verified business domain/website.",
        )

    # 3. NEEDS_REVIEW: Everything else (explain exact reason clearly for human reviewer)
    reasons = []
    if extracted.intent not in {"SALES", "PARTNERSHIP"}:
        reasons.append(f"intent is {extracted.intent}")
    if extracted.confidence_score < 0.75:
        reasons.append(f"confidence score ({extracted.confidence_score:.2f}) is below 0.75")
    if not has_contact:
        reasons.append("missing contact information")
    if enrichment.is_free_email and not enrichment.website_live:
        reasons.append("submitted via free email provider without verified company website")
    elif not has_verified_business:
        reasons.append("could not verify business email MX or live website")
    if enrichment.enrichment_errors:
        reasons.append(f"enrichment warnings ({len(enrichment.enrichment_errors)})")

    reason_str = "Routed to human review because " + ", ".join(reasons) + "."
    return "NEEDS_REVIEW", reason_str