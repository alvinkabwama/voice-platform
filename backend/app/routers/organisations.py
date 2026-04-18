# routers/organisations.py
# ─────────────────────────────────────────────────────────────────────────────
# Organisation management endpoints.
#
# Endpoints:
#   GET    /orgs         — list all orgs with campaign/call counts
#   POST   /orgs         — create a new organisation
#   PATCH  /orgs/{id}    — rename an organisation
#   DELETE /orgs/{id}    — delete an org (only if it has no campaigns or users)
#
# All endpoints are restricted to Octech admins (require_octech_admin).
# ─────────────────────────────────────────────────────────────────────────────

import re
import logging
from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import select, func
from app.database import get_db
from app.models import Organisation, Campaign, Call, User
from app.dependencies import require_octech_admin

log = logging.getLogger("octech.orgs")
router = APIRouter()


# ─────────────────────────────────────────────────────────────────────────────
# Pydantic schemas
# ─────────────────────────────────────────────────────────────────────────────

class OrgCreate(BaseModel):
    # Display name, e.g. "Housing Finance Bank Uganda"
    name: str
    # URL-safe identifier, e.g. "hfb". Auto-generated from name if omitted.
    slug: str | None = None
    # "client" for a bank/client org; "admin" is reserved for Octech itself
    role: str = "client"


class OrgRename(BaseModel):
    # New display name for the organisation
    name: str


# ─────────────────────────────────────────────────────────────────────────────
# Helpers
# ─────────────────────────────────────────────────────────────────────────────

def _slug_from_name(name: str) -> str:
    """Converts a display name to a URL-safe slug, e.g. 'HFB Uganda' → 'hfb-uganda'."""
    slug = name.lower().strip()
    slug = re.sub(r"[^a-z0-9]+", "-", slug)  # replace non-alphanumeric runs with hyphens
    return slug.strip("-")


async def _org_stats(db: AsyncSession, org_id) -> tuple[int, int]:
    """Returns (campaign_count, call_count) for a given org ID."""
    camp_count = (await db.execute(
        select(func.count()).where(Campaign.organisation_id == org_id)
    )).scalar()
    call_count = (await db.execute(
        select(func.count()).where(Call.organisation_id == org_id)
    )).scalar()
    return camp_count, call_count


# ─────────────────────────────────────────────────────────────────────────────
# GET /orgs — list all organisations
# ─────────────────────────────────────────────────────────────────────────────

@router.get("")
async def list_organisations(
    db: AsyncSession = Depends(get_db),
    user: dict = Depends(require_octech_admin),
):
    """
    Returns all organisations with their campaign and call counts.
    Used on the Admin Panel to show a platform-wide overview.
    """
    log.info("Admin %s listing all organisations", user.get("sub"))

    result = await db.execute(select(Organisation).order_by(Organisation.name))
    orgs = result.scalars().all()

    out = []
    for org in orgs:
        campaign_count, call_count = await _org_stats(db, org.id)
        out.append({
            "id":             str(org.id),
            "name":           org.name,
            "slug":           org.slug,
            "role":           org.role,
            "campaign_count": campaign_count,
            "call_count":     call_count,
            "created_at":     org.created_at,
        })

    log.info("Returning %d organisations", len(out))
    return out


# ─────────────────────────────────────────────────────────────────────────────
# POST /orgs — create a new organisation
# ─────────────────────────────────────────────────────────────────────────────

@router.post("")
async def create_organisation(
    body: OrgCreate,
    db: AsyncSession = Depends(get_db),
    user: dict = Depends(require_octech_admin),
):
    """
    Creates a new organisation. Slug is auto-derived from the name if not
    provided. Returns 409 if the slug is already taken.
    """
    if body.role not in ("admin", "client"):
        raise HTTPException(status_code=400, detail="Role must be 'admin' or 'client'")

    # Derive slug from name if caller didn't supply one
    slug = body.slug.strip().lower() if body.slug else _slug_from_name(body.name)

    # Validate slug format: lowercase alphanumeric + hyphens only
    if not re.match(r"^[a-z0-9][a-z0-9-]*[a-z0-9]$", slug) and len(slug) >= 2:
        raise HTTPException(status_code=400, detail="Slug must be lowercase alphanumeric with hyphens (e.g. 'hfb-uganda')")

    # Reject duplicate slugs — they must be globally unique
    existing = await db.execute(select(Organisation).where(Organisation.slug == slug))
    if existing.scalar_one_or_none():
        raise HTTPException(status_code=409, detail=f"An organisation with slug '{slug}' already exists")

    org = Organisation(name=body.name.strip(), slug=slug, role=body.role)
    db.add(org)
    await db.commit()
    await db.refresh(org)

    log.info("Organisation created id=%s name=%s slug=%s by sub=%s", org.id, org.name, org.slug, user.get("sub"))

    return {
        "id":             str(org.id),
        "name":           org.name,
        "slug":           org.slug,
        "role":           org.role,
        "campaign_count": 0,
        "call_count":     0,
        "created_at":     org.created_at,
    }


# ─────────────────────────────────────────────────────────────────────────────
# PATCH /orgs/{id} — rename an organisation
# ─────────────────────────────────────────────────────────────────────────────

@router.patch("/{org_id}")
async def rename_organisation(
    org_id: str,
    body: OrgRename,
    db: AsyncSession = Depends(get_db),
    user: dict = Depends(require_octech_admin),
):
    """Updates the display name of an organisation. Slug is not changed."""
    import uuid as _uuid
    result = await db.execute(select(Organisation).where(Organisation.id == _uuid.UUID(org_id)))
    org = result.scalar_one_or_none()
    if not org:
        raise HTTPException(status_code=404, detail="Organisation not found")

    org.name = body.name.strip()
    await db.commit()

    log.info("Organisation id=%s renamed to '%s' by sub=%s", org_id, org.name, user.get("sub"))
    return {"id": str(org.id), "name": org.name, "slug": org.slug, "role": org.role}


# ─────────────────────────────────────────────────────────────────────────────
# DELETE /orgs/{id} — delete an organisation
# ─────────────────────────────────────────────────────────────────────────────

@router.delete("/{org_id}")
async def delete_organisation(
    org_id: str,
    db: AsyncSession = Depends(get_db),
    user: dict = Depends(require_octech_admin),
):
    """
    Permanently deletes an organisation.
    Blocked if the org still has campaigns or users — delete those first.
    Blocked if the caller is trying to delete their own org.
    """
    import uuid as _uuid
    result = await db.execute(select(Organisation).where(Organisation.id == _uuid.UUID(org_id)))
    org = result.scalar_one_or_none()
    if not org:
        raise HTTPException(status_code=404, detail="Organisation not found")

    # Prevent deleting the caller's own org — would log them out immediately
    if org_id == user.get("org_id"):
        raise HTTPException(status_code=400, detail="You cannot delete your own organisation")

    # Count campaigns and users still linked to this org
    campaign_count, _ = await _org_stats(db, org.id)
    user_count = (await db.execute(
        select(func.count()).where(User.organisation_id == org.id)
    )).scalar()

    if campaign_count > 0 or user_count > 0:
        raise HTTPException(
            status_code=409,
            detail=f"Cannot delete: org still has {campaign_count} campaign(s) and {user_count} user(s). Remove them first.",
        )

    await db.delete(org)
    await db.commit()

    log.info("Organisation id=%s deleted by sub=%s", org_id, user.get("sub"))
    return {"message": "Organisation deleted", "org_id": org_id}
