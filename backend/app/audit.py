# app/audit.py
# ─────────────────────────────────────────────────────────────────────────────
# Shared helper for writing audit log entries.
#
# Usage — call write_audit() inside a route handler before db.commit():
#
#   write_audit(db,
#       organisation_id=campaign.organisation_id,
#       user=user,                        # the JWT payload dict from get_current_user
#       action="campaign.pause",
#       entity_type="campaign",
#       entity_id=str(campaign.id),
#       entity_name=campaign.name,
#       details={"status_before": "running"},
#   )
#   await db.commit()   # ← commits both the main change AND the audit entry
#
# If you need to audit a system action (no user, e.g. webhook auto-suppress),
# pass user=None — the user_id column will be NULL.
#
# Failures in write_audit are caught and logged as warnings — they never bubble
# up and never block the main operation.
# ─────────────────────────────────────────────────────────────────────────────

import uuid
import logging
from sqlalchemy.ext.asyncio import AsyncSession
from app.models import AuditLog

log = logging.getLogger("octech.audit")


def write_audit(
    db: AsyncSession,
    *,
    organisation_id: uuid.UUID,
    user: dict | None,
    action: str,
    entity_type: str | None = None,
    entity_id: str | None = None,
    entity_name: str | None = None,
    details: dict | None = None,
) -> None:
    """
    Queues an audit log entry to be written when the caller commits the session.
    This function is synchronous — it adds to the session but does not commit.

    Parameters:
        db              — the current AsyncSession (shared with the main operation)
        organisation_id — which org this action belongs to
        user            — JWT payload dict from get_current_user, or None for system actions
        action          — dot-notation action string, e.g. "campaign.launch"
        entity_type     — the type of thing being acted on: "campaign", "user", "suppression"
        entity_id       — UUID of the affected entity as a string
        entity_name     — human-readable name at the time of action (denormalised)
        details         — optional dict with extra context (e.g. before/after values)
    """
    try:
        user_id = None
        if user and user.get("sub"):
            try:
                user_id = uuid.UUID(user["sub"])
            except ValueError:
                pass

        entry = AuditLog(
            organisation_id=organisation_id,
            user_id=user_id,
            action=action,
            entity_type=entity_type,
            entity_id=entity_id,
            entity_name=entity_name,
            details=details,
        )
        db.add(entry)

    except Exception as exc:
        # Audit log failures must never block the actual operation.
        log.warning("Failed to queue audit entry action=%s: %s", action, exc)
