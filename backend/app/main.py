import logging
import time
import uuid
from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from slowapi import _rate_limit_exceeded_handler
from slowapi.errors import RateLimitExceeded
from app.limiter import limiter
from app.config import settings
from app.routers import auth, organisations, campaigns, calls, analytics, webhooks, contacts, users, inbound, suppression, audit

# ---------------------------------------------------------------------------
# Logging setup
# ---------------------------------------------------------------------------
logging.basicConfig(
    level=logging.DEBUG,
    format="%(asctime)s [%(levelname)s] %(name)s — %(message)s",
    datefmt="%H:%M:%S",
)
log = logging.getLogger("octech")

# Silence noisy third-party loggers
logging.getLogger("sqlalchemy.engine").setLevel(logging.WARNING)
logging.getLogger("asyncpg").setLevel(logging.WARNING)
logging.getLogger("passlib").setLevel(logging.WARNING)

# ---------------------------------------------------------------------------
# App
# ---------------------------------------------------------------------------
app = FastAPI(title="Octech Voice Platform", version="0.1.0")

# Attach the limiter to the app state so slowapi's middleware can find it,
# and register the 429 error handler that returns a clean JSON response.
app.state.limiter = limiter
app.add_exception_handler(RateLimitExceeded, _rate_limit_exceeded_handler)

app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.ALLOWED_ORIGINS.split(","),
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

# ---------------------------------------------------------------------------
# Request / response logging middleware
# ---------------------------------------------------------------------------
@app.middleware("http")
async def log_requests(request: Request, call_next):
    req_id = str(uuid.uuid4())[:8]
    start = time.perf_counter()

    log.info(
        "[%s] → %s %s | origin=%s | content-type=%s",
        req_id,
        request.method,
        request.url.path,
        request.headers.get("origin", "—"),
        request.headers.get("content-type", "—"),
    )

    try:
        response = await call_next(request)
    except Exception as exc:
        log.exception("[%s] ✗ Unhandled exception: %s", req_id, exc)
        return JSONResponse(status_code=500, content={"detail": "Internal server error"})

    elapsed_ms = (time.perf_counter() - start) * 1000
    level = logging.WARNING if response.status_code >= 400 else logging.INFO
    log.log(
        level,
        "[%s] ← %s %s | %d | %.1fms",
        req_id,
        request.method,
        request.url.path,
        response.status_code,
        elapsed_ms,
    )
    return response

# ---------------------------------------------------------------------------
# Routers
# ---------------------------------------------------------------------------
app.include_router(auth.router,          prefix="/auth",      tags=["auth"])
app.include_router(organisations.router, prefix="/orgs",      tags=["orgs"])
app.include_router(campaigns.router,     prefix="/campaigns", tags=["campaigns"])
app.include_router(calls.router,         prefix="/calls",     tags=["calls"])
app.include_router(analytics.router,     prefix="/analytics", tags=["analytics"])
# Contacts and campaign launch — contacts live under /campaigns/{id}/contacts
app.include_router(contacts.router,      prefix="/campaigns",     tags=["contacts"])
app.include_router(users.router,         prefix="/users",     tags=["users"])
app.include_router(inbound.router,       prefix="/inbound",      tags=["inbound"])
app.include_router(suppression.router,   prefix="/suppression",  tags=["suppression"])
app.include_router(audit.router,         prefix="/audit",         tags=["audit"])
# Webhook router has no JWT auth — it uses x-vapi-secret header verification instead
app.include_router(webhooks.router,      prefix="/webhooks/vapi", tags=["webhooks"])

@app.get("/health")
def health():
    log.debug("Health check called")
    return {"status": "ok", "service": "Octech Voice Platform"}
