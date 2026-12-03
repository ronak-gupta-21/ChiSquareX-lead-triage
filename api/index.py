import sys
from pathlib import Path
from urllib.parse import parse_qs, urlencode
ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
import app.database, app.models, app.schemas, app.services.enrichment, app.services.llm, app.services.triage, app.services.webhook
from app.main import app as fastapi_app

async def app(scope, receive, send):
    qs = parse_qs(scope.get("query_string", b"").decode())
    if "__path" in qs:
        orig = qs.pop("__path")[0]
        scope["path"] = "/" + orig.lstrip("/")
        scope["query_string"] = urlencode(qs, doseq=True).encode()
    elif scope.get("path", "").startswith("/python"):
        scope["path"] = scope["path"][len("/python"):] or "/"
    await fastapi_app(scope, receive, send)
