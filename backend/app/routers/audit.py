# app/routers/audit.py
# ─────────────────────────────────────────────────────────────────────────────
# Audit log — read-only view of all admin actions for an organisation.
#
# Endpoint:
#   GET /audit — paginated list of audit log entries, newest first
#
# Access:
#   All authenticated users can read (analysts see their org's log in read-only).
#   Octech admins can pass ?org_id= to view any org's log.
#
# Filtering:
#   ?action=campaign.launch  — filter by exact action
#   ?entity_type=campaign    — filter by entity type
#   ?page=1&per_page=50      — pagination
# ─────────────────────────────────────────────────────────────────────────────

import uuid
import logging
from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy import select, func
from sqlalchemy.ext.asyncio import AsyncSession

from app.database import get_db
from app.dependencies import get_current_user
from app.models import AuditLog, User

log = logging.getLogger("octech.audit")
router = APIRouter()


@router.get("")
async def list_audit_log(
    org_id: str | None = None,
    action: str | None = None,
    entity_type: str | None = None,
    page: int = 1,
    per_page: int = 50,
    db: AsyncSession = Depends(get_db),
    user: dict = Depends(get_current_user),
):
    """
    Returns a paginated audit log for the organisation, newest entries first.

    Octech admins may pass ?org_id= to inspect any org's log.
    All other users see only their own organisation's entries.
    """
    # Resolve target org
    if user["org_role"] == "admin" and org_id:
        try:
            target_org_id = uuid.UUID(org_id)
        except ValueError:
            raise HTTPException(status_code=400, detail="org_id is not a valid UUID")
    else:
        target_org_id = uuid.UUID(user["org_id"])

    offset = (page - 1) * per_page

    # Build base query with optional filters
    base_filter = [AuditLog.organisation_id == target_org_id]
    if action:
        base_filter.append(AuditLog.action == action)
    if entity_type:
        base_filter.append(AuditLog.entity_type == entity_type)

    # Total count
    count_result = await db.execute(
        select(func.count()).select_from(AuditLog).where(*base_filter)
    )
    total = count_result.scalar()

    # Fetch entries with optional actor join
    entries_result = await db.execute(
        select(AuditLog, User.email)
        .outerjoin(User, AuditLog.user_id == User.id)
        .where(*base_filter)
        .order_by(AuditLog.created_at.desc())
        .offset(offset)
        .limit(per_page)
    )
    rows = entries_result.all()

    return {
        "total": total,
        "page": page,
        "per_page": per_page,
        "entries": [
            {
                "id":           str(entry.id),
                "action":       entry.action,
                "entity_type":  entry.entity_type,
                "entity_id":    entry.entity_id,
                "entity_name":  entry.entity_name,
                "details":      entry.details,
                "user_id":      str(entry.user_id) if entry.user_id else None,
                "actor_email":  actor_email,   # null if user deleted or system action
                "created_at":   entry.created_at,
            }
            for entry, actor_email in rows
        ],
    }
