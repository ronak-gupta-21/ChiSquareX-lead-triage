# Architecture & Engineering Decisions

## Architecture Overview
I built the pipeline on FastAPI + Neon PostgreSQL and deployed it as a single Vercel Python serverless function (`api/index.py`). Every inbound lead runs through four explicit stages: ingestion/deduplication -> Gemini structured extraction -> live DNS MX & HTTP website enrichment -> deterministic routing (`triage.py`). Every step logs a timestamped entry to `audit_trace` so reviewers can see exactly why a lead was qualified, held, or rejected.

## 1. Batch CSV Concurrency & Rate Limits
Free-tier Gemini and live DNS/HTTP checks fail or time out if 50 rows fire simultaneously. In the CSV upload handler, I capped concurrency at 3 workers (`asyncio.Semaphore(3)`). Each row runs inside its own `try/except` block—if a row is missing `raw_text` or has malformed columns, the pipeline records a row-level error and keeps processing the remaining rows instead of aborting the upload.

## 2. Deduplication Strategy
To stop duplicate submissions from burning LLM quota or firing duplicate webhooks, the ingestion layer checks Neon before calling Gemini. If `external_id` is supplied, it matches on that; otherwise it matches on normalized `raw_text`. Duplicates append a `DEDUPLICATED` event to the existing lead's `audit_trace` and return the stored record with `is_duplicate: true`.

## 3. LLM Reliability
I validate every Gemini response against a strict Pydantic schema (`ExtractedLead`) with explicit enums and `null` defaults for missing fields. If Gemini returns malformed JSON or hits a transient `503`/`429`, the service retries once. If it still fails, it falls back to `intent="UNKNOWN"` with `confidence_score=0` and routes to `NEEDS_REVIEW`—never dropping a lead or auto-rejecting it on an API outage.

## 4. API Security & Input Hardening
- **Secrets:** `DATABASE_URL` and `GEMINI_API_KEY` stay strictly in Vercel environment variables (`.env` is gitignored).
- **Payload Validation:** FastAPI validation errors on `/api/ingest` are normalized to `400 Bad Request` with clear JSON error details whenever `raw_text` is missing, empty, or non-string.
- **SSRF Protection:** Before fetching an inferred company domain, `_is_safe_public_domain()` resolves DNS and blocks loopback, RFC1918 private, link-local, and reserved IP ranges, with a strict `5.0s` `httpx` timeout.

## Real Bug Encountered & Next 2-Week Plan
- **Bug Fixed:** On Vercel, rewriting `/(.*)` to `/python/$1` caused all subpaths (`/api/ingest`, `/api/leads`) to fail with `404` before reaching `api/index.py`. I fixed this by rewriting to `/python?__path=$1` and restoring `scope["path"]` inside the ASGI wrapper. I also caught a logic bug where LLM fallback errors had `intent="UNKNOWN"` and `email=None`, causing `triage.py` to classify them as `REJECTED` instead of `NEEDS_REVIEW`; adding an explicit check for automated extraction failures fixed this.
- **With 2 More Weeks:** I would move bulk CSV processing off synchronous request handlers onto a background queue (Inngest or QStash) to handle 10k+ row files, sign outbound webhook payloads with an HMAC header, and add role-based auth for internal reviewers.
