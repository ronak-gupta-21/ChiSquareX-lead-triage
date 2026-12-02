import os
import json
import asyncio
from typing import Tuple, List
from google import genai
from google.genai import types
from app.schemas import ExtractedLead

client = genai.Client(api_key=os.getenv("GEMINI_API_KEY"))

SYSTEM_PROMPT = """
You are a strict B2B lead data extractor. Extract structured fields from the raw inbound message.

CRITICAL RULES:
1. NEVER hallucinate or guess missing details. If contact_name, email, company_name, company_domain, or budget is not explicitly stated or directly derivable from an email domain (e.g., rohan@acmelogistics.io -> company_domain: "acmelogistics.io"), set it to null.
2. Do NOT infer company_domain from free email providers like gmail.com, yahoo.com, outlook.com, hotmail.com, icloud.com, or protonmail.com.
3. Populate `missing_fields` with the exact field names from ["contact_name", "email", "company_name", "company_domain", "budget"] that are null.
4. Classify `intent` strictly as one of:
   - SALES: Wants to buy, get pricing, schedule a demo, or build a product/integration.
   - PARTNERSHIP: Wants to collaborate, co-market, resell, or integrate as a partner.
   - SUPPORT: Existing customer asking for help, bug fixes, billing issues, or account support.
   - SPAM: Unsolicited promo, SEO/follower spam, gibberish, or irrelevant junk.
   - UNKNOWN: Unclear intent or too vague to classify.
5. Classify `urgency` as HIGH (ASAP, urgent, this week, immediate deadline), MEDIUM (next month, Q1/Q2, exploring soon), or LOW (no timeline mentioned or spam).
6. Set `confidence_score` between 0.0 and 1.0 reflecting how clear and unambiguous the lead's intent and details are.
"""

TRACKED_FIELDS = ["contact_name", "email", "company_name", "company_domain", "budget"]


async def extract_lead_data(raw_text: str, source: str) -> Tuple[ExtractedLead, List[str]]:
    """
    Calls Gemini 2.5 Flash with structured JSON output.
    Retries once on validation/parsing errors, falling back safely to NEEDS_REVIEW state.
    """
    logs = []
    prompt = f"Source channel: {source}\nRaw message:\n{raw_text}"

    for attempt in range(1, 3):
        try:
            # Run synchronous SDK call in thread pool so FastAPI event loop stays non-blocking
            response = await asyncio.to_thread(
                client.models.generate_content,
                model="gemini-3.5-flash-lite",
                contents=prompt,
                config=types.GenerateContentConfig(
                    system_instruction=SYSTEM_PROMPT,
                    response_mime_type="application/json",
                    response_schema=ExtractedLead,
                    temperature=0.1,
                ),
            )

            raw_json = response.text
            data = json.loads(raw_json)
            extracted = ExtractedLead.model_validate(data)

            # Enforce deterministic missing_fields consistency in Python
            actual_missing = [
                f for f in TRACKED_FIELDS if getattr(extracted, f) in (None, "", [])
            ]
            extracted.missing_fields = actual_missing

            logs.append(f"LLM extraction succeeded on attempt {attempt}.")
            return extracted, logs

        except Exception as exc:
            logs.append(f"LLM attempt {attempt} failed: {type(exc).__name__} - {str(exc)[:150]}")
            if attempt == 1:
                await asyncio.sleep(0.8)

    # Safe fallback so pipeline never crashes on LLM failure/malformed output
    logs.append("LLM fallback triggered: routing safely to NEEDS_REVIEW.")
    fallback = ExtractedLead(
        intent="UNKNOWN",
        urgency="LOW",
        summary="Automated extraction failed; manual review required.",
        confidence_score=0.0,
        missing_fields=TRACKED_FIELDS.copy(),
    )
    return fallback, logs