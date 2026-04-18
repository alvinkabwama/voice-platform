# routers/suppression.py
# ─────────────────────────────────────────────────────────────────────────────
# Compliance suppression list — phone numbers that must never be called again.
#
# Endpoints:
#   GET    /suppression          — list suppressed numbers for the org (paginated)
#   POST   /suppression          — add a single number manually
#   POST   /suppression/upload   — bulk-add numbers from a CSV file
#   DELETE /suppression/{id}     — remove a specific entry
#
# Access control:
#   GET              — all users (analysts can view)
#   POST / DELETE    — org admins and Octech admins only; analysts are blocked
#   Octech admins    — can pass ?org_id= to manage any org's list
#
# Numbers are normalised to E.164 before being stored. Duplicate numbers for
# the same org are rejected (unique constraint at DB level, checked in code first
# to give a useful error message).
# ─────────────────────────────────────────────────────────────────────────────

from __future__ import annotations

import csv
import io
import logging
import uuid

from fastapi import APIRouter, Depends, HTTPException, UploadFile, File
from pydantic import BaseModel
from sqlalchemy import select, func
from sqlalchemy.ext.asyncio import AsyncSession

from app.database import get_db
from app.dependencies import get_current_user
from app.models import SuppressionList
# Reuse the phone normaliser from contacts — same rules (Uganda E.164)
from app.routers.contacts import normalise_phone
from app.audit import write_audit

log = logging.getLogger("octech.suppression")
router = APIRouter()


# ─────────────────────────────────────────────────────────────────────────────
# Helper — resolve which org the caller is acting on
# ─────────────────────────────────────────────────────────────────────────────

def _resolve_org_id(user: dict, org_id_query: str | None) -> uuid.UUID:
    """
    Returns the target organisation UUID.
    Octech admins may pass ?org_id= to act on behalf of another org.
    All other users are locked to their own org.
    """
    if user["org_role"] == "admin" and org_id_query:
        try:
            return uuid.UUID(org_id_query)
        except ValueError:
            raise HTTPException(status_code=400, detail="org_id is not a valid UUID")
    return uuid.UUID(user["org_id"])


# ─────────────────────────────────────────────────────────────────────────────
# GET /suppression — list suppressed numbers
# ─────────────────────────────────────────────────────────────────────────────

@router.get("")
async def list_suppression(
    org_id: str | None = None,
    page: int = 1,
    per_page: int = 50,
    db: AsyncSession = Depends(get_db),
    user: dict = Depends(get_current_user),
):
    """
    Returns a paginated list of suppressed phone numbers for the org.
    All users (including analysts) can view the suppression list.
    """
    target_org_id = _resolve_org_id(user, org_id)

    offset = (page - 1) * per_page

    # Fetch page of entries, newest first so recent opt-outs are visible immediately
    entries_result = await db.execute(
        select(SuppressionList)
        .where(SuppressionList.organisation_id == target_org_id)
        .order_by(SuppressionList.added_at.desc())
        .offset(offset)
        .limit(per_page)
    )
    entries = entries_result.scalars().all()

    # Total count for pagination
    count_result = await db.execute(
        select(func.count()).where(SuppressionList.organisation_id == target_org_id)
    )
    total = count_result.scalar()

    return {
        "total": total,
        "page": page,
        "per_page": per_page,
        "entries": [
            {
                "id": str(e.id),
                "phone_number": e.phone_number,
                "reason": e.reason,
                "added_at": e.added_at,
                "added_by_user_id": str(e.added_by_user_id) if e.added_by_user_id else None,
            }
            for e in entries
        ],
    }


# ─────────────────────────────────────────────────────────────────────────────
# POST /suppression — add a single number manually
# ─────────────────────────────────────────────────────────────────────────────

class AddSuppressionEntry(BaseModel):
    # The phone number to suppress — will be normalised to E.164 before saving
    phone_number: str
    # Why this number is being suppressed (default = "manual")
    reason: str = "manual"


@router.post("")
async def add_suppression(
    body: AddSuppressionEntry,
    org_id: str | None = None,
    db: AsyncSession = Depends(get_db),
    user: dict = Depends(get_current_user),
):
    """
    Adds a single phone number to the suppression list.
    The number is normalised to E.164 before being stored.
    Returns 409 if the number is already suppressed for this org.
    """
    if user.get("user_role") == "analyst":
        raise HTTPException(status_code=403, detail="Analysts cannot modify the suppression list")

    target_org_id = _resolve_org_id(user, org_id)

    # Normalise to E.164 so lookups are consistent regardless of how numbers were entered
    e164, error = normalise_phone(body.phone_number)
    if error:
        raise HTTPException(status_code=400, detail=f"Invalid phone number: {error}")

    # Check for an existing entry before attempting to insert — gives a clear error message
    existing = await db.execute(
        select(SuppressionList).where(
            SuppressionList.organisation_id == target_org_id,
            SuppressionList.phone_number == e164,
        )
    )
    if existing.scalar_one_or_none():
        raise HTTPException(status_code=409, detail=f"{e164} is already on the suppression list")

    entry = SuppressionList(
        organisation_id=target_org_id,
        phone_number=e164,
        reason=body.reason or "manual",
        # Record which admin added it — null when inserted automatically by the webhook
        added_by_user_id=uuid.UUID(user["sub"]) if user.get("sub") else None,
    )
    db.add(entry)
    write_audit(db, organisation_id=target_org_id, user=user,
                action="suppression.add", entity_type="suppression",
                entity_name=e164, details={"reason": body.reason or "manual"})
    await db.commit()
    await db.refresh(entry)

    log.info(
        "Suppressed phone=%s org=%s reason=%s by user=%s",
        e164, target_org_id, entry.reason, user.get("sub"),
    )

    return {
        "id": str(entry.id),
        "phone_number": entry.phone_number,
        "reason": entry.reason,
        "added_at": entry.added_at,
    }


# ─────────────────────────────────────────────────────────────────────────────
# POST /suppression/upload — bulk-add from CSV
# ─────────────────────────────────────────────────────────────────────────────

@router.post("/upload")
async def upload_suppression_csv(
    file: UploadFile = File(...),
    org_id: str | None = None,
    db: AsyncSession = Depends(get_db),
    user: dict = Depends(get_current_user),
):
    """
    Bulk-adds phone numbers to the suppression list from a CSV file.

    Expected CSV columns (case-insensitive):
      phone_number  (or 'phone' or 'number')

    Numbers that are already suppressed or cannot be normalised are skipped.
    Returns a summary of how many were added and skipped.
    """
    if user.get("user_role") == "analyst":
        raise HTTPException(status_code=403, detail="Analysts cannot modify the suppression list")

    target_org_id = _resolve_org_id(user, org_id)

    raw_bytes = await file.read()
    try:
        content = raw_bytes.decode("utf-8-sig")   # Strip Excel BOM if present
    except UnicodeDecodeError:
        content = raw_bytes.decode("latin-1")     # Fallback for Windows-encoded CSVs

    reader = csv.DictReader(io.StringIO(content))
    if reader.fieldnames is None:
        raise HTTPException(status_code=400, detail="CSV file appears to be empty")

    # Find the phone number column (flexible matching)
    header_map = {h.strip().lower().replace(" ", "_"): h for h in reader.fieldnames}
    phone_col = header_map.get("phone_number") or header_map.get("phone") or header_map.get("number")
    if not phone_col:
        raise HTTPException(
            status_code=400,
            detail="CSV must have a column named 'phone_number', 'phone', or 'number'",
        )

    # Pre-load this org's existing suppressed numbers to detect duplicates in memory
    existing_result = await db.execute(
        select(SuppressionList.phone_number).where(
            SuppressionList.organisation_id == target_org_id
        )
    )
    suppressed_set: set[str] = {row[0] for row in existing_result.all()}

    added = 0
    skipped = 0
    errors: list[str] = []
    added_by_user_id = uuid.UUID(user["sub"]) if user.get("sub") else None

    for row_num, row in enumerate(reader, start=2):
        raw_phone = row.get(phone_col, "").strip()
        e164, error = normalise_phone(raw_phone)

        if error:
            errors.append(f"Row {row_num}: {error}")
            skipped += 1
            continue

        # Skip already-suppressed numbers (both from DB and from this upload batch)
        if e164 in suppressed_set:
            skipped += 1
            continue

        suppressed_set.add(e164)   # Track in-memory to handle duplicates within the file
        db.add(SuppressionList(
            organisation_id=target_org_id,
            phone_number=e164,
            reason="csv_upload",
            added_by_user_id=added_by_user_id,
        ))
        added += 1

    write_audit(db, organisation_id=target_org_id, user=user,
                action="suppression.bulk_upload", entity_type="suppression",
                details={"added": added, "skipped": skipped})
    await db.commit()

    log.info(
        "Suppression CSV upload: added=%d skipped=%d org=%s by user=%s",
        added, skipped, target_org_id, user.get("sub"),
    )

    return {
        "message": f"Added {added} numbers, {skipped} skipped",
        "added": added,
        "skipped": skipped,
        "errors": errors[:20],   # Cap at 20 to keep response size sane
    }


# ─────────────────────────────────────────────────────────────────────────────
# DELETE /suppression/{entry_id} — remove a suppressed number
# ─────────────────────────────────────────────────────────────────────────────

@router.delete("/{entry_id}")
async def remove_suppression(
    entry_id: str,
    db: AsyncSession = Depends(get_db),
    user: dict = Depends(get_current_user),
):
    """
    Removes a suppressed number so it can be called again.
    Only org admins and Octech admins can remove entries.
    """
    if user.get("user_role") == "analyst":
        raise HTTPException(status_code=403, detail="Analysts cannot modify the suppression list")

    try:
        entry_uuid = uuid.UUID(entry_id)
    except ValueError:
        raise HTTPException(status_code=400, detail="entry_id is not a valid UUID")

    result = await db.execute(
        select(SuppressionList).where(SuppressionList.id == entry_uuid)
    )
    entry = result.scalar_one_or_none()

    if not entry:
        raise HTTPException(status_code=404, detail="Suppression entry not found")

    # Client users can only remove entries belonging to their own org
    if user["org_role"] != "admin" and str(entry.organisation_id) != user["org_id"]:
        raise HTTPException(status_code=403, detail="Access denied")

    phone = entry.phone_number
    write_audit(db, organisation_id=entry.organisation_id, user=user,
                action="suppression.remove", entity_type="suppression",
                entity_name=phone)
    await db.delete(entry)
    await db.commit()

    log.info("Removed %s from suppression list by user=%s", phone, user.get("sub"))

    return {"message": f"Removed {phone} from suppression list", "phone_number": phone}
