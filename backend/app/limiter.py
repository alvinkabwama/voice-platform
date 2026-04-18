# app/limiter.py
# ─────────────────────────────────────────────────────────────────────────────
# Shared rate-limiter instance used across all routers.
#
# Defined in its own module to avoid a circular import:
#   main.py imports routers → routers need the limiter → limiter must not
#   import from main.py (which hasn't finished initialising yet).
#
# Usage in a router:
#   from fastapi import Request
#   from app.limiter import limiter
#
#   @router.post("/login")
#   @limiter.limit("5/minute")
#   async def login(request: Request, ...):
#       ...
#
# The limiter is registered on the FastAPI app in main.py:
#   app.state.limiter = limiter
#   app.add_exception_handler(RateLimitExceeded, _rate_limit_exceeded_handler)
# ─────────────────────────────────────────────────────────────────────────────

from slowapi import Limiter
from slowapi.util import get_remote_address

# Key function: rate-limit by client IP address.
# In production behind a proxy (nginx, Cloudflare), configure X-Forwarded-For
# trust in uvicorn so get_remote_address reads the real client IP, not the proxy.
limiter = Limiter(key_func=get_remote_address)
