# routers/calls.py
# ─────────────────────────────────────────────────────────────────────────────
# Handles the GET /calls endpoint — returns a paginated list of calls
# for a given campaign.
#
# Supports filtering by:
#   campaign_id — required, which campaign to fetch calls for
#   outcome     — optional, e.g. "interested" or "not_interested"
#   search      — optional, searches by contact name
#   page        — pagination page number (default 1)
#   per_page    — results per page (default 20, max 100)
# ─────────────────────────────────────────────────────────────────────────────

import uuid
import logging
from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import select
from app.database import get_db
from app.models import Call, Campaign
from app.dependencies import get_current_user

log = logging.getLogger("octech.calls")
router = APIRouter()


@router.get("")
async def list_calls(
    # campaign_id is required — we always need to know which campaign we're querying
    campaign_id: str = Query(...),
    outcome: str = Query(None),       # Optional filter: only return calls with this outcome
    search: str = Query(None),        # Optional filter: search contact names
    page: int = Query(1, ge=1),       # Page number, minimum 1
    per_page: int = Query(20, ge=1, le=100),  # Results per page, max 100
    db: AsyncSession = Depends(get_db),
    user: dict = Depends(get_current_user),
):
    """
    Returns a paginated list of calls for the specified campaign.
    Enforces org-level access control — client users can only see their own org's calls.
    """
    log.info("Listing calls campaign_id=%s outcome=%s search=%s page=%d", campaign_id, outcome, search, page)

    # First verify the campaign exists and the user is allowed to access it
    camp_result = await db.execute(
        select(Campaign).where(Campaign.id == uuid.UUID(campaign_id))
    )
    campaign = camp_result.scalar_one_or_none()

    if not campaign:
        log.warning("Campaign id=%s not found", campaign_id)
        raise HTTPException(status_code=404, detail="Campaign not found")

    # Block client users from accessing another org's campaign calls
    if user["org_role"] != "admin" and str(campaign.organisation_id) != user["org_id"]:
        log.warning("Forbidden: user org=%s tried to access calls for campaign org=%s", user["org_id"], campaign.organisation_id)
        raise HTTPException(status_code=403, detail="Access denied")

    # Build the query — start with all calls for this campaign
    query = select(Call).where(Call.campaign_id == uuid.UUID(campaign_id))

    # Apply optional filters
    if outcome:
        query = query.where(Call.outcome == outcome)
    if search:
        # ilike = case-insensitive LIKE — matches names containing the search term
        query = query.where(Call.contact_name.ilike(f"%{search}%"))

    # Sort newest first, then paginate
    query = query.order_by(Call.called_at.desc())
    query = query.offset((page - 1) * per_page).limit(per_page)

    result = await db.execute(query)
    calls = result.scalars().all()

    log.info("Returning %d calls", len(calls))

    # Return only the fields the frontend needs — never return password hashes or internal IDs
    return [
        {
            "id": str(c.id),
            "contact_name": c.contact_name,
            "phone_number": c.phone_number,
            "status": c.status,
            "outcome": c.outcome,
            "duration_seconds": c.duration_seconds,
            "cost_usd": c.cost_usd,
            "sentiment": c.sentiment,
            "lead_score": c.lead_score,
            "called_at": c.called_at,
        }
        for c in calls
    ]
