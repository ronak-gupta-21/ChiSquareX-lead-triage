# Architecture & Design Decisions

## 1. System Architecture
FastAPI backend deployed as a Vercel Python serverless function backed by Neon PostgreSQL. Each lead flows through a deterministic four-stage pipeline (ingestion + deduplication -> LLM extraction -> live DNS/HTTP enrichment -> rule-based triage + outbound webhook), with every step recorded in a JSON `audit_trace`.

## 2. Batch CSV Concurrency & Rate Limits
Bulk CSV uploads use `asyncio.Semaphore(3)` to cap concurrent LLM and DNS/HTTP requests at 3 workers, preventing free-tier 429 rate-limit spikes and Vercel function timeouts. Each row is isolated in a `try/except` block so malformed rows or missing `raw_text` return per-row error reports without aborting the batch.

## 3. Deduplication Strategy
Before invoking the LLM, the ingestion layer checks for an existing record matching `external_id` (if provided) or normalized `raw_text` across UI, CSV, and webhook submissions. Duplicates append a `DEDUPLICATED` entry to the existing lead `audit_trace` and return the cached result instead of wasting LLM tokens or firing duplicate outbound webhooks.

## 4. LLM Reliability
Extracted outputs are enforced via Pydantic schemas with strict enums and `null` defaults for missing fields. Transient JSON or provider errors trigger a 2-attempt retry; if both fail, the pipeline emits a low-confidence `UNKNOWN` fallback that triage explicitly routes to `NEEDS_REVIEW` so no lead is ever dropped or silently rejected.

## 5. API Security & Input Hardening
- **Secrets:** All API keys and DB credentials live strictly in server environment variables (`.env` isolated from Git).
- **Validation:** `RequestValidationError` is normalized to `400 Bad Request` when `raw_text` is missing, empty, or non-string.
- **SSRF Guard:** Before fetching any inferred company domain, `_is_safe_public_domain` resolves DNS and blocks loopback, private (RFC1918), link-local, and reserved IP ranges under a 5s HTTP timeout.

## 6. Real Bug Fixed & Next 2-Week Hardening
- **Bug Fixed:** On Vercel, rewriting `/(.*)` to `/python/$1` caused `404` errors on subpaths like `/api/ingest` before invoking the single-file `api/index.py` function. Fixed by rewriting to `/python?__path=$1` and restoring `scope["path"]` inside the ASGI wrapper, then updating `triage.py` so LLM fallback failures route to `NEEDS_REVIEW` instead of `REJECTED`.
- **Next 2 Weeks:** Move bulk CSV processing to a queue-worker architecture (Inngest/QStash) for 10,000+ rows, add HMAC signatures to outbound webhooks, and introduce role-based reviewer auth for internal ops teams.
