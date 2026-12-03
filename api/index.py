import sys
from pathlib import Path
ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
import app.database, app.models, app.schemas, app.services.enrichment, app.services.llm, app.services.triage, app.services.webhook
from fastapi import Request
from app.main import app, index

@app.get("/api/index")
@app.get("/api/index/")
async def vercel_root(request: Request):
    return await index(request)
