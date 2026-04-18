# dependencies.py
# ─────────────────────────────────────────────────────────────────────────────
# FastAPI "dependencies" are reusable functions that run before a route handler.
# You declare them as parameters using Depends(...) and FastAPI injects them
# automatically.
#
# This file provides two auth dependencies:
#   get_current_user     — extracts and validates the JWT from the request header.
#                          Any route that needs to know who is calling it uses this.
#   require_octech_admin — same as above but also blocks non-Octech users.
#                          Used on admin-only routes like /orgs.
# ─────────────────────────────────────────────────────────────────────────────

import logging
from fastapi import Depends, HTTPException, Header
from app.auth import decode_token

log = logging.getLogger("octech.dependencies")


async def get_current_user(authorization: str = Header(...)):
    """
    Reads the Authorization header, strips the "Bearer " prefix, and decodes
    the JWT token. Returns the token payload as a dict with keys:
      sub, org_id, org_role, user_role, exp

    Raises HTTP 401 if the header is missing or the token is invalid/expired.

    Usage in a route:
        @router.get("/something")
        async def my_route(user: dict = Depends(get_current_user)):
            print(user["org_id"])  # the org this user belongs to
    """
    try:
        # Strip "Bearer " from the front — the standard HTTP auth header format
        token = authorization.replace("Bearer ", "")
        payload = decode_token(token)
        log.debug("Authenticated user sub=%s org_id=%s org_role=%s", payload.get("sub"), payload.get("org_id"), payload.get("org_role"))
        return payload
    except Exception as e:
        log.warning("Auth failed: %s", e)
        raise HTTPException(status_code=401, detail="Invalid or expired token")


async def require_octech_admin(user: dict = Depends(get_current_user)):
    """
    Extends get_current_user — additionally requires the caller to be from the
    Octech organisation (org_role == "admin").

    Raises HTTP 403 if the user is from a client org (e.g. HFB or Stanbic).

    Usage in a route:
        @router.get("/admin-only")
        async def admin_route(user: dict = Depends(require_octech_admin)):
            ...
    """
    if user.get("org_role") != "admin":
        log.warning("Forbidden: user org_role=%s tried to access admin route", user.get("org_role"))
        raise HTTPException(status_code=403, detail="Octech admin access only")
    return user
