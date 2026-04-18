# app/routers/users.py
# ─────────────────────────────────────────────────────────────────────────────
# User management endpoints.
#
# Endpoints:
#   GET    /users              — list users visible to the caller
#   POST   /users              — create a new user account
#   PATCH  /users/{id}/role    — change a user's role (admin ↔ analyst)
#   DELETE /users/{id}         — delete a user account
#
# Access rules:
#   Octech admin (org_role=admin) → can list/create/delete users across ALL orgs
#   Client org admin (user_role=admin, org_role=client) → can manage users in
#     their own org only
#   Analyst → read-only, cannot call any write endpoint
# ─────────────────────────────────────────────────────────────────────────────

import uuid
import logging

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.database import get_db
from app.dependencies import get_current_user
from app.models import User, Organisation
from app.auth import hash_password    # bcrypt hash for the initial password
from app.audit import write_audit

log = logging.getLogger("octech.users")
router = APIRouter()


# ─────────────────────────────────────────────────────────────────────────────
# Pydantic schemas
# ─────────────────────────────────────────────────────────────────────────────

class UserCreate(BaseModel):
    # The organisation this user belongs to.
    # Octech admin can set any org_id; client org admin must leave it blank
    # (defaults to their own org) or explicitly pass their own org_id.
    org_id: str | None = None

    email: str
    full_name: str | None = None

    # Temporary password — the user should be asked to change it on first login.
    # In production this would be replaced by an email invite flow.
    password: str

    # Role within their organisation: "admin" = full access, "analyst" = read-only
    role: str = "admin"


class UserRoleUpdate(BaseModel):
    # Only "admin" and "analyst" are valid role values
    role: str


class UserPasswordReset(BaseModel):
    # The new temporary password to set — user should change it on next login
    new_password: str


# ─────────────────────────────────────────────────────────────────────────────
# GET /users — list users
# ─────────────────────────────────────────────────────────────────────────────

@router.get("")
async def list_users(
    db: AsyncSession = Depends(get_db),
    user: dict = Depends(get_current_user),
):
    """
    Returns all users the caller is allowed to see.

    Octech admin → all users on the platform with their org name.
    Client org admin → only users in their own organisation.
    Analyst → 403 (analysts have no need to view the user list).
    """
    if user.get("user_role") == "analyst":
        raise HTTPException(status_code=403, detail="Analysts cannot view user accounts")

    log.info("List users request by sub=%s org_role=%s", user.get("sub"), user.get("org_role"))

    # Join User → Organisation so we can return the org name alongside each user
    query = (
        select(User, Organisation.name.label("org_name"), Organisation.role.label("org_role_label"))
        .join(Organisation, User.organisation_id == Organisation.id)
    )

    # Client org admins only see their own org's users
    if user["org_role"] != "admin":
        query = query.where(User.organisation_id == uuid.UUID(user["org_id"]))

    query = query.order_by(Organisation.name, User.full_name)
    result = await db.execute(query)
    rows = result.all()

    return [
        {
            "id":        str(u.id),
            "email":     u.email,
            "full_name": u.full_name,
            "role":      u.role,           # "admin" or "analyst" within their org
            "org_id":    str(u.organisation_id),
            "org_name":  org_name,
            "org_role":  org_role_label,   # "admin" (Octech) or "client" (bank)
            "created_at": u.created_at,
        }
        for u, org_name, org_role_label in rows
    ]


# ─────────────────────────────────────────────────────────────────────────────
# POST /users — create a new user
# ─────────────────────────────────────────────────────────────────────────────

@router.post("")
async def create_user(
    body: UserCreate,
    db: AsyncSession = Depends(get_db),
    user: dict = Depends(get_current_user),
):
    """
    Creates a new user account.

    Octech admin can create users for any organisation by passing org_id.
    Client org admin can only create users in their own organisation.
    Role must be "admin" or "analyst".
    """
    if user.get("user_role") == "analyst":
        raise HTTPException(status_code=403, detail="Analysts cannot create user accounts")

    log.info("Create user request email=%s by sub=%s", body.email, user.get("sub"))

    # Validate role value
    if body.role not in ("admin", "analyst"):
        raise HTTPException(status_code=400, detail="Role must be 'admin' or 'analyst'")

    # Determine which org to create the user in
    if user["org_role"] == "admin":
        # Octech admin: use the provided org_id or default to their own org
        target_org_id = uuid.UUID(body.org_id) if body.org_id else uuid.UUID(user["org_id"])
    else:
        # Client org admin: always their own org, ignore any provided org_id
        target_org_id = uuid.UUID(user["org_id"])

    # Verify the target org exists
    org_result = await db.execute(select(Organisation).where(Organisation.id == target_org_id))
    org = org_result.scalar_one_or_none()
    if not org:
        raise HTTPException(status_code=404, detail="Organisation not found")

    # Check email is not already taken
    existing = await db.execute(select(User).where(User.email == body.email.lower().strip()))
    if existing.scalar_one_or_none():
        raise HTTPException(status_code=409, detail="A user with this email already exists")

    new_user = User(
        organisation_id=target_org_id,
        email=body.email.lower().strip(),
        full_name=body.full_name,
        password_hash=hash_password(body.password),
        role=body.role,
    )
    db.add(new_user)
    write_audit(db, organisation_id=target_org_id, user=user,
                action="user.create", entity_type="user",
                entity_id=None,  # populated after commit via refresh
                entity_name=body.email,
                details={"role": body.role, "org_id": str(target_org_id)})
    await db.commit()
    await db.refresh(new_user)

    log.info("User created id=%s email=%s org_id=%s role=%s", new_user.id, new_user.email, target_org_id, body.role)

    return {
        "id":        str(new_user.id),
        "email":     new_user.email,
        "full_name": new_user.full_name,
        "role":      new_user.role,
        "org_id":    str(new_user.organisation_id),
        "org_name":  org.name,
        "created_at": new_user.created_at,
    }


# ─────────────────────────────────────────────────────────────────────────────
# PATCH /users/{id}/role — update a user's role
# ─────────────────────────────────────────────────────────────────────────────

@router.patch("/{user_id}/role")
async def update_user_role(
    user_id: str,
    body: UserRoleUpdate,
    db: AsyncSession = Depends(get_db),
    user: dict = Depends(get_current_user),
):
    """Promotes or demotes a user between 'admin' and 'analyst' roles."""
    if user.get("user_role") == "analyst":
        raise HTTPException(status_code=403, detail="Analysts cannot modify user roles")

    if body.role not in ("admin", "analyst"):
        raise HTTPException(status_code=400, detail="Role must be 'admin' or 'analyst'")

    result = await db.execute(select(User).where(User.id == uuid.UUID(user_id)))
    target = result.scalar_one_or_none()

    if not target:
        raise HTTPException(status_code=404, detail="User not found")

    # Client org admins can only manage users within their own org
    if user["org_role"] != "admin" and str(target.organisation_id) != user["org_id"]:
        raise HTTPException(status_code=403, detail="You can only manage users in your own organisation")

    # Prevent a user from demoting themselves — that could lock them out
    if str(target.id) == user["sub"]:
        raise HTTPException(status_code=400, detail="You cannot change your own role")

    target.role = body.role
    await db.commit()

    log.info("User id=%s role updated to %s by sub=%s", user_id, body.role, user.get("sub"))

    return {"message": f"Role updated to '{body.role}'", "user_id": user_id}


# ─────────────────────────────────────────────────────────────────────────────
# DELETE /users/{id} — delete a user account
# ─────────────────────────────────────────────────────────────────────────────

@router.delete("/{user_id}")
async def delete_user(
    user_id: str,
    db: AsyncSession = Depends(get_db),
    user: dict = Depends(get_current_user),
):
    """
    Permanently deletes a user account.
    Historical call data and campaign records are not affected — only the
    login account is removed.
    """
    if user.get("user_role") == "analyst":
        raise HTTPException(status_code=403, detail="Analysts cannot delete user accounts")

    result = await db.execute(select(User).where(User.id == uuid.UUID(user_id)))
    target = result.scalar_one_or_none()

    if not target:
        raise HTTPException(status_code=404, detail="User not found")

    # Client org admins can only delete users within their own org
    if user["org_role"] != "admin" and str(target.organisation_id) != user["org_id"]:
        raise HTTPException(status_code=403, detail="You can only delete users in your own organisation")

    # Prevent self-deletion — would immediately invalidate their own session
    if str(target.id) == user["sub"]:
        raise HTTPException(status_code=400, detail="You cannot delete your own account")

    write_audit(db, organisation_id=target.organisation_id, user=user,
                action="user.delete", entity_type="user",
                entity_id=str(target.id), entity_name=target.email)
    await db.delete(target)
    await db.commit()

    log.info("User id=%s deleted by sub=%s", user_id, user.get("sub"))

    return {"message": "User deleted successfully", "user_id": user_id}


# ─────────────────────────────────────────────────────────────────────────────
# POST /users/{id}/reset-password — admin sets a new password for a user
# ─────────────────────────────────────────────────────────────────────────────

@router.post("/{user_id}/reset-password")
async def reset_user_password(
    user_id: str,
    body: UserPasswordReset,
    db: AsyncSession = Depends(get_db),
    user: dict = Depends(get_current_user),
):
    """
    Allows an admin to set a new temporary password for another user.
    The affected user should be asked to change it on their next login.
    Analysts cannot call this endpoint.
    """
    if user.get("user_role") == "analyst":
        raise HTTPException(status_code=403, detail="Analysts cannot reset passwords")

    if len(body.new_password) < 8:
        raise HTTPException(status_code=400, detail="New password must be at least 8 characters")

    result = await db.execute(select(User).where(User.id == uuid.UUID(user_id)))
    target = result.scalar_one_or_none()

    if not target:
        raise HTTPException(status_code=404, detail="User not found")

    # Client org admins can only reset passwords for users within their own org
    if user["org_role"] != "admin" and str(target.organisation_id) != user["org_id"]:
        raise HTTPException(status_code=403, detail="You can only reset passwords for users in your own organisation")

    target.password_hash = hash_password(body.new_password)
    await db.commit()

    log.info("Password reset for user id=%s by sub=%s", user_id, user.get("sub"))
    return {"message": "Password reset successfully", "user_id": user_id}
