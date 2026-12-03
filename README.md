# Lead Intake & Triage Engine

A standalone Forward Deployed Engineer (FDE) lead intake, LOM extraction, live DNS/HTTP enrichment, and deterministic triage pipeline.

- **Live Dashboard & API:** https://chi-square-x-lead-triage.vercel.app
- **Stack:** FastAPI, PostgreSQL (Neon), Google Gemini API, dnspython, httpx, BeautifulSoup4, Vercel Serverless

## Features
- **Multi-Channel Ingestion:** Single-lead web form with clickable presets, bulk CSV upload (concurrent batch processing with per-row error isolation), and public rest endpoint (`optional external_id`).
- **Structured LLM Extraction:** Pydantic schema validation, automatic retries, and graceful fallback to `NEEDS_REVIEW` on upstream API failures.
- **Live External Enrichment:** DNS MX record verification, free-email provider flagging, and SSRF-guarded HTTP website check (5s timeout + `title` extraction).
- **Deterministic Triage & Human Review:** Rule-based routing (`AUTO_QUALIFIED`, `NEEDS_REVIEW`, `REJECTED`), editable human review queue, full audit trace, CSV export, and configurable outbound webhook with manual retry.

## Test the Live Public Webhook API

```bash
curl -X POST https://chi-square-x-lead-triage.vercel.app/api/ingest \
  -H "Content-Type: application/json" \
  -d '{
    "source": "email",
    "raw_text": "Hey team, I'm Rohan from Acme Logistics (rohan@acmelogistics.io). Looking to automate our invoice processing ASAP. Budget around $8k, need something live next month."
  }'
```

## Local Setup

```bash
python -m venv venv
venv\Scripts\activate
pip install -r requirements.txt
# Add DATABASE_URL and GEMINI_API_KEY to .env
uvicorn app.main:app --reload
```
