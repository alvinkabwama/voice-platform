import logging
from fastapi import APIRouter, Depends, HTTPException, Request
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import select
from pydantic import BaseModel
from app.database import get_db
from app.models import User, Organisation
from app.auth import verify_password, hash_password, create_token, create_refresh_token, decode_refresh_token
from app.dependencies import get_current_user
from app.limiter import limiter

log = logging.getLogger("octech.auth")
router = APIRouter()

class LoginRequest(BaseModel):
    email: str
    password: str

class ChangePasswordRequest(BaseModel):
    # The user's current password — verified before the change is applied
    current_password: str
    # The new password to set — must be at least 8 characters
    new_password: str

@router.post("/login")
@limiter.limit("5/minute")
async def login(request: Request, body: LoginRequest, db: AsyncSession = Depends(get_db)):
    log.info("Login attempt for email=%s", body.email)

    result = await db.execute(select(User).where(User.email == body.email))
    user = result.scalar_one_or_none()

    if not user:
        log.warning("Login failed — no user found for email=%s", body.email)
        raise HTTPException(status_code=401, detail="Invalid email or password")

    log.debug("User found: id=%s org_id=%s role=%s", user.id, user.organisation_id, user.role)

    if not verify_password(body.password, user.password_hash):
        log.warning("Login failed — wrong password for email=%s", body.email)
        raise HTTPException(status_code=401, detail="Invalid email or password")

    org_result = await db.execute(select(Organisation).where(Organisation.id == user.organisation_id))
    org = org_result.scalar_one()

    log.debug("Org found: id=%s name=%s role=%s", org.id, org.name, org.role)

    access_token  = create_token(
        user_id=str(user.id),
        org_id=str(user.organisation_id),
        org_role=org.role,
        user_role=user.role,
    )
    # Refresh token carries only the user ID — roles are re-read from DB on refresh
    refresh_token = create_refresh_token(user_id=str(user.id))

    log.info("Login success — email=%s org=%s org_role=%s", user.email, org.name, org.role)

    return {
        "access_token": access_token,
        "refresh_token": refresh_token,
        "user": {
            "id": str(user.id),
            "email": user.email,
            "full_name": user.full_name,
            "org_id": str(user.organisation_id),
            "org_role": org.role,
            "org_name": org.name,
            "user_role": user.role,
        },
    }


# ─────────────────────────────────────────────────────────────────────────────
# POST /auth/refresh — exchange a refresh token for a new access + refresh pair
# ─────────────────────────────────────────────────────────────────────────────

class RefreshRequest(BaseModel):
    # The refresh token returned from the last login or refresh call
    refresh_token: str

@router.post("/refresh")
async def refresh(body: RefreshRequest, db: AsyncSession = Depends(get_db)):
    """
    Exchanges a valid refresh token for a new access token + refresh token pair.

    Why re-read from DB instead of trusting the token payload?
      The refresh token carries only the user ID. We re-query the user and org
      so that any permission changes (e.g. role change, org change) take effect
      within one refresh cycle rather than waiting for the user to log out and
      back in.

    Refresh token rotation: we issue a fresh refresh token on every call.
    The old one remains technically valid until its 7-day expiry (we don't
    maintain a revocation list in this POC), but the client replaces it
    immediately so it is effectively single-use.
    """
    import uuid as _uuid

    try:
        payload = decode_refresh_token(body.refresh_token)
    except ValueError as exc:
        log.warning("Refresh rejected — %s", exc)
        raise HTTPException(status_code=401, detail=str(exc))

    user_id = payload.get("sub")
    result = await db.execute(select(User).where(User.id == _uuid.UUID(user_id)))
    user = result.scalar_one_or_none()

    if not user:
        log.warning("Refresh rejected — user sub=%s not found", user_id)
        raise HTTPException(status_code=401, detail="User not found")

    org_result = await db.execute(select(Organisation).where(Organisation.id == user.organisation_id))
    org = org_result.scalar_one()

    # Issue fresh tokens — access token carries current roles from DB
    new_access  = create_token(
        user_id=str(user.id),
        org_id=str(user.organisation_id),
        org_role=org.role,
        user_role=user.role,
    )
    new_refresh = create_refresh_token(user_id=str(user.id))

    log.info("Token refreshed for user sub=%s", user_id)

    return {
        "access_token": new_access,
        "refresh_token": new_refresh,
        "user": {
            "id": str(user.id),
            "email": user.email,
            "full_name": user.full_name,
            "org_id": str(user.organisation_id),
            "org_role": org.role,
            "org_name": org.name,
            "user_role": user.role,
        },
    }


# ─────────────────────────────────────────────────────────────────────────────
# POST /auth/change-password — self-service password change
# ─────────────────────────────────────────────────────────────────────────────

@router.post("/change-password")
async def change_password(
    body: ChangePasswordRequest,
    db: AsyncSession = Depends(get_db),
    user: dict = Depends(get_current_user),
):
    """
    Allows a logged-in user to change their own password.
    Verifies the current password before applying the change.
    The new password must be at least 8 characters.
    """
    if len(body.new_password) < 8:
        raise HTTPException(status_code=400, detail="New password must be at least 8 characters")

    import uuid as _uuid
    result = await db.execute(select(User).where(User.id == _uuid.UUID(user["sub"])))
    db_user = result.scalar_one_or_none()
    if not db_user:
        raise HTTPException(status_code=404, detail="User not found")

    # Verify the current password before allowing any change
    if not verify_password(body.current_password, db_user.password_hash):
        log.warning("Change-password failed — wrong current password for sub=%s", user["sub"])
        raise HTTPException(status_code=400, detail="Current password is incorrect")

    db_user.password_hash = hash_password(body.new_password)
    await db.commit()

    log.info("Password changed for user sub=%s", user["sub"])
    return {"message": "Password changed successfully"}
