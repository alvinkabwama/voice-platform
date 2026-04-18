# app/routers/contacts.py
# ─────────────────────────────────────────────────────────────────────────────
# Handles contacts (the list of people to call) and campaign launching.
#
# Endpoints:
#   POST /campaigns/{id}/contacts/upload   — upload a CSV of contacts
#   GET  /campaigns/{id}/contacts          — list all contacts for a campaign
#   POST /campaigns/{id}/launch            — fire outbound calls to all pending contacts
#   GET  /campaigns/{id}/phone-numbers     — list Vapi phone numbers (for admin setup)
#
# CSV format expected (flexible column detection):
#   name, phone_number   (headers are case-insensitive, order doesn't matter)
#   John Doe, 0700123456
#   Jane Smith, +256701234567
#
# Phone number normalisation:
#   Ugandan numbers starting with 0 → +256XXXXXXXXX
#   Numbers already in E.164 (+...) → left as-is
#   Anything else → marked as skipped with reason "invalid number format"
#
# Campaign launch:
#   Submits all pending contacts to Vapi as a single campaign batch. Vapi handles
#   concurrency, retries, and calling windows. Each contact carries
#   metadata.platform_campaign_id (via assistant_overrides) so the webhook can
#   route completed calls back to the correct campaign in our database.
# ─────────────────────────────────────────────────────────────────────────────

import csv
import io
import logging
import re
import uuid

from fastapi import APIRouter, Depends, HTTPException, Request, UploadFile, File
from pydantic import BaseModel
from sqlalchemy import select, func
from sqlalchemy.ext.asyncio import AsyncSession

import re
from datetime import datetime, time as dt_time
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from vapi import AsyncVapi
from vapi.core.api_error import ApiError
from vapi.types.schedule_plan import SchedulePlan

from app.config import settings
from app.database import get_db
from app.dependencies import get_current_user
from app.models import Campaign, Contact, Organisation, SuppressionList
from app.vapi_client import create_vapi_campaign, VapiError
from app.limiter import limiter
from app.audit import write_audit

log = logging.getLogger("octech.contacts")
router = APIRouter()

# ─────────────────────────────────────────────────────────────────────────────
# Phone number normalisation
# ─────────────────────────────────────────────────────────────────────────────

# Uganda country code — extend this list when supporting other markets
_COUNTRY_CODE = "+256"

# Strip everything except digits and the leading +
_STRIP_RE = re.compile(r"[^\d+]")


def normalise_phone(raw: str) -> tuple[str | None, str | None]:
    """
    Converts a raw phone number string to E.164 format.

    Rules (Uganda-specific for this POC):
      0700123456        → +256700123456   (local format, strip leading 0)
      256700123456      → +256700123456   (country code without +)
      +256700123456     → +256700123456   (already correct)
      +1234567890       → +1234567890     (international, left as-is)

    Returns (e164_number, error_reason).
    error_reason is None when the number is valid.
    """
    if not raw or not raw.strip():
        return None, "empty number"

    # Remove spaces, dashes, parentheses — keep digits and leading +
    cleaned = _STRIP_RE.sub("", raw.strip())

    if not cleaned:
        return None, "no digits found"

    # Already fully qualified E.164
    if cleaned.startswith("+"):
        if len(cleaned) < 8:
            return None, f"number too short: {raw}"
        return cleaned, None

    # Local Ugandan format: 07XXXXXXXX or 03XXXXXXXX (10 digits, starts with 0)
    if cleaned.startswith("0") and len(cleaned) == 10:
        return f"{_COUNTRY_CODE}{cleaned[1:]}", None

    # Country code without +: 256XXXXXXXXX (12 digits for Uganda)
    if cleaned.startswith("256") and len(cleaned) == 12:
        return f"+{cleaned}", None

    # 9-digit number with no leading 0 (e.g. 700123456) — assume Uganda
    if len(cleaned) == 9 and cleaned[0] in ("7", "3", "4"):
        return f"{_COUNTRY_CODE}{cleaned}", None

    return None, f"unrecognised format: {raw}"


# ─────────────────────────────────────────────────────────────────────────────
# Helper — fetch and check campaign access
# ─────────────────────────────────────────────────────────────────────────────

async def _get_campaign(campaign_id: str, user: dict, db: AsyncSession) -> Campaign:
    """Fetches the campaign and enforces org-level access control."""
    result = await db.execute(
        select(Campaign).where(Campaign.id == uuid.UUID(campaign_id))
    )
    campaign = result.scalar_one_or_none()

    if not campaign:
        raise HTTPException(status_code=404, detail="Campaign not found")

    if user["org_role"] != "admin" and str(campaign.organisation_id) != user["org_id"]:
        raise HTTPException(status_code=403, detail="Access denied")

    return campaign


# ─────────────────────────────────────────────────────────────────────────────
# POST /campaigns/{id}/contacts/upload — upload contacts CSV
# ─────────────────────────────────────────────────────────────────────────────

@router.post("/{campaign_id}/contacts/upload")
@limiter.limit("10/hour")
async def upload_contacts(
    request: Request,
    campaign_id: str,
    file: UploadFile = File(...),
    db: AsyncSession = Depends(get_db),
    user: dict = Depends(get_current_user),
):
    """
    Parses a CSV file and stores each row as a Contact record.

    Expected CSV columns (case-insensitive, any order):
      name          — contact's full name (optional)
      phone_number  — phone number in any recognisable format

    Duplicate phone numbers within the same campaign are skipped.
    Numbers that cannot be normalised to E.164 are stored with status=skipped.

    Returns a summary: total rows, imported, skipped, and the skip reasons.
    """
    log.info(
        "Contact CSV upload for campaign_id=%s filename=%s by user sub=%s",
        campaign_id, file.filename, user.get("sub"),
    )

    # Analysts are read-only — only org admins and Octech admins can upload contacts
    if user.get("user_role") == "analyst":
        raise HTTPException(status_code=403, detail="Analysts cannot upload contacts")

    campaign = await _get_campaign(campaign_id, user, db)

    # Read and decode the uploaded file
    raw_bytes = await file.read()
    try:
        content = raw_bytes.decode("utf-8-sig")  # utf-8-sig strips Excel BOM if present
    except UnicodeDecodeError:
        content = raw_bytes.decode("latin-1")    # Fallback for Windows-encoded CSVs

    reader = csv.DictReader(io.StringIO(content))

    # Normalise header names to lowercase with underscores
    if reader.fieldnames is None:
        raise HTTPException(status_code=400, detail="CSV file appears to be empty")

    # Build a mapping from normalised header → original header
    header_map: dict[str, str] = {}
    for h in reader.fieldnames:
        normalised = h.strip().lower().replace(" ", "_")
        header_map[normalised] = h

    # We need at least a phone number column
    phone_col = header_map.get("phone_number") or header_map.get("phone") or header_map.get("number")
    name_col = header_map.get("name") or header_map.get("full_name") or header_map.get("contact_name")

    if not phone_col:
        raise HTTPException(
            status_code=400,
            detail="CSV must have a column named 'phone_number', 'phone', or 'number'",
        )

    # Only block numbers that are pending or dialling — already queued but not yet called.
    # Numbers that are called/failed/skipped can be re-added for a follow-up call.
    existing_result = await db.execute(
        select(Contact.phone_number).where(
            Contact.campaign_id == campaign.id,
            Contact.status.in_(["pending", "dialling"]),
        )
    )
    existing_numbers: set[str] = {row[0] for row in existing_result.all()}

    # Load all suppressed numbers for this org.
    # Any contact whose E.164 number appears here must be skipped — they opted out
    # of all future calls and must not be contacted again.
    suppressed_result = await db.execute(
        select(SuppressionList.phone_number).where(
            SuppressionList.organisation_id == campaign.organisation_id
        )
    )
    suppressed_numbers: set[str] = {row[0] for row in suppressed_result.all()}

    imported = 0
    skipped = 0
    skip_reasons: list[str] = []

    for row_num, row in enumerate(reader, start=2):  # start=2 because row 1 is headers
        raw_phone = row.get(phone_col, "").strip()
        raw_name = row.get(name_col, "").strip() if name_col else None

        # Normalise to E.164
        e164, error = normalise_phone(raw_phone)

        if error:
            skip_reasons.append(f"Row {row_num}: {error}")
            db.add(Contact(
                organisation_id=campaign.organisation_id,
                campaign_id=campaign.id,
                name=raw_name or None,
                phone_number=raw_phone or "unknown",
                status="skipped",
                skip_reason=error,
            ))
            skipped += 1
            continue

        # Skip numbers on the suppression list — they opted out of all future calls
        if e164 in suppressed_numbers:
            skip_reasons.append(f"Row {row_num}: suppressed (opted out) {e164}")
            db.add(Contact(
                organisation_id=campaign.organisation_id,
                campaign_id=campaign.id,
                name=raw_name or None,
                phone_number=e164,
                status="skipped",
                skip_reason="suppressed",
            ))
            skipped += 1
            continue

        # Skip duplicates within this campaign
        if e164 in existing_numbers:
            skip_reasons.append(f"Row {row_num}: duplicate number {e164}")
            skipped += 1
            continue

        existing_numbers.add(e164)  # Track in-memory to catch dupes within this upload

        db.add(Contact(
            organisation_id=campaign.organisation_id,
            campaign_id=campaign.id,
            name=raw_name or None,
            phone_number=e164,
            status="pending",
        ))
        imported += 1

    await db.commit()

    # Sync campaign.total_contacts to the current count of valid (non-skipped) contacts.
    # We recount from the DB rather than using the local `imported` counter so that
    # repeated uploads accumulate correctly (e.g. 50 + 30 = 80, not just 30).
    count_result = await db.execute(
        select(func.count()).where(
            Contact.campaign_id == campaign.id,
            Contact.status != "skipped",
        )
    )
    campaign.total_contacts = count_result.scalar()
    write_audit(db, organisation_id=campaign.organisation_id, user=user,
                action="contact.upload", entity_type="campaign",
                entity_id=str(campaign.id), entity_name=campaign.name,
                details={"imported": imported, "skipped": skipped})
    await db.commit()

    log.info(
        "Contact upload complete campaign_id=%s imported=%d skipped=%d total_contacts=%d",
        campaign_id, imported, skipped, campaign.total_contacts,
    )

    return {
        "message": f"Uploaded {imported} contacts, {skipped} skipped",
        "imported": imported,
        "skipped": skipped,
        "skip_reasons": skip_reasons[:20],  # Cap at 20 to keep response size sane
    }


# ─────────────────────────────────────────────────────────────────────────────
# GET /campaigns/{id}/contacts — list contacts for a campaign
# ─────────────────────────────────────────────────────────────────────────────

@router.get("/{campaign_id}/contacts")
async def list_contacts(
    campaign_id: str,
    db: AsyncSession = Depends(get_db),
    user: dict = Depends(get_current_user),
):
    """Returns all contacts for this campaign with their current status."""
    campaign = await _get_campaign(campaign_id, user, db)

    result = await db.execute(
        select(Contact)
        .where(Contact.campaign_id == campaign.id)
        .order_by(Contact.created_at)
    )
    contacts = result.scalars().all()

    # Summary counts by status
    counts: dict[str, int] = {}
    rows = []
    for c in contacts:
        counts[c.status] = counts.get(c.status, 0) + 1
        rows.append({
            "id": str(c.id),
            "name": c.name,
            "phone_number": c.phone_number,
            "status": c.status,
            "skip_reason": c.skip_reason,
            "vapi_call_id": c.vapi_call_id,
        })

    return {
        "total": len(rows),
        "counts": counts,
        "contacts": rows,
    }


# ─────────────────────────────────────────────────────────────────────────────
# GET /campaigns/{id}/phone-numbers — list available Vapi phone numbers
# Admin only — used to pick which number to call from
# ─────────────────────────────────────────────────────────────────────────────

@router.get("/{campaign_id}/phone-numbers")
async def list_phone_numbers(
    campaign_id: str,
    db: AsyncSession = Depends(get_db),
    user: dict = Depends(get_current_user),
):
    """
    Returns all phone numbers available on the Vapi account.
    Octech admin uses this to see which number to assign to the campaign.
    """
    if user["org_role"] != "admin":
        raise HTTPException(status_code=403, detail="Only Octech admins can view phone numbers")

    await _get_campaign(campaign_id, user, db)   # Access check

    try:
        client = AsyncVapi(token=settings.VAPI_API_KEY)
        numbers = await client.phone_numbers.list()
    except ApiError as exc:
        raise HTTPException(status_code=502, detail=f"Could not fetch phone numbers from Vapi: {exc.body}")

    return [
        {
            "id": n.id,
            "number": getattr(n, "number", None),
            "provider": getattr(n, "provider", None),
        }
        for n in numbers
    ]


# ─────────────────────────────────────────────────────────────────────────────
# Calling window helpers
# ─────────────────────────────────────────────────────────────────────────────

_TIME_RE = re.compile(r"^(\d{1,2}):(\d{2})$")

# Maps the lowercase day names stored in settings to Python's weekday() integers
# (Monday = 0 … Sunday = 6) so we can compare against datetime.weekday().
_DAY_INDEX = {
    "monday": 0, "tuesday": 1, "wednesday": 2,
    "thursday": 3, "friday": 4, "saturday": 5, "sunday": 6,
}


def _build_schedule_plan(campaign_settings: dict) -> SchedulePlan | None:
    """
    Builds a Vapi SchedulePlan from the campaign's calling window settings.

    Returns None when no calling window is configured, which tells Vapi to
    start calling immediately. When a window is configured:

    - Validates that today (in the campaign's timezone) is a permitted calling day.
      Raises ValueError if it is not, so the caller can return a clear 400.
    - Sets earliest_at to today at calling_start_time in the campaign timezone.
    - Sets latest_at to today at calling_end_time in the campaign timezone.

    Vapi will not place any calls before earliest_at and will stop queuing new
    calls after latest_at. Calls already in progress complete normally.
    """
    s = campaign_settings or {}

    calling_days  = s.get("calling_days")   # e.g. ["monday", "friday"]
    start_str     = s.get("calling_start_time")   # "HH:MM"
    end_str       = s.get("calling_end_time")     # "HH:MM"
    tz_name       = s.get("calling_timezone", "Africa/Kampala")

    # If none of the window fields are configured, launch immediately
    if not any([calling_days, start_str, end_str]):
        return None

    # Resolve timezone — fall back to UTC if the stored name is invalid
    try:
        tz = ZoneInfo(tz_name)
    except ZoneInfoNotFoundError:
        log.warning("Unknown timezone '%s' in campaign settings — falling back to Africa/Kampala", tz_name)
        tz = ZoneInfo("Africa/Kampala")

    now_local = datetime.now(tz)
    today_name = now_local.strftime("%A").lower()   # e.g. "monday"

    # Validate that today is a permitted calling day
    if calling_days:
        valid_days = [d.lower() for d in calling_days if d.lower() in _DAY_INDEX]
        if valid_days and today_name not in valid_days:
            readable = ", ".join(d.capitalize() for d in valid_days)
            raise ValueError(
                f"Today is {today_name.capitalize()} which is not a permitted calling day "
                f"for this campaign ({readable}). Adjust the calling window or launch on a valid day."
            )

    def _parse_time(t_str: str) -> dt_time:
        """Parses 'HH:MM' into a time object. Raises ValueError on bad format."""
        m = _TIME_RE.match(t_str.strip())
        if not m:
            raise ValueError(f"Invalid time format '{t_str}' — expected HH:MM")
        return dt_time(int(m.group(1)), int(m.group(2)), tzinfo=tz)

    # Build earliest_at — today at calling_start_time in the campaign's timezone.
    # If no start time is set, use now (start immediately within today's window).
    if start_str:
        start_time = _parse_time(start_str)
        earliest_at = now_local.replace(
            hour=start_time.hour, minute=start_time.minute, second=0, microsecond=0
        )
        # If the start window has already passed today, launch now rather than
        # returning an error — the admin chose to launch late, honour that.
        if earliest_at < now_local:
            earliest_at = now_local
    else:
        earliest_at = now_local

    # Build latest_at — today at calling_end_time in the campaign's timezone.
    # If no end time is set, Vapi will keep trying until all contacts are called.
    latest_at = None
    if end_str:
        end_time = _parse_time(end_str)
        latest_at = now_local.replace(
            hour=end_time.hour, minute=end_time.minute, second=0, microsecond=0
        )
        if latest_at <= earliest_at:
            raise ValueError(
                f"Calling end time ({end_str}) must be after start time "
                f"({start_str or 'now'}). Fix the campaign's calling window settings."
            )

    return SchedulePlan(earliest_at=earliest_at, latest_at=latest_at)


# ─────────────────────────────────────────────────────────────────────────────
# POST /campaigns/{id}/launch — submit all pending contacts to Vapi as a campaign
# ─────────────────────────────────────────────────────────────────────────────

# Default Vapi phone number ID for the POC — the only number on the account
POC_PHONE_NUMBER_ID = "cc984b85-4a92-40e2-af8e-e394e75cdcfc"


class LaunchOptions(BaseModel):
    # Override the phone number to call from (defaults to the POC number)
    phone_number_id: str = POC_PHONE_NUMBER_ID
    # Maximum number of contacts to submit in this launch (useful for test runs)
    limit: int | None = None


@router.post("/{campaign_id}/launch")
async def launch_campaign(
    campaign_id: str,
    body: LaunchOptions = LaunchOptions(),
    db: AsyncSession = Depends(get_db),
    user: dict = Depends(get_current_user),
):
    """
    Submits all pending contacts to Vapi as a single campaign batch.

    Vapi's campaign API handles concurrency (stays within the account's call
    concurrency limit), automatic retries, and scheduling. We no longer loop
    and fire individual calls — that responsibility belongs to Vapi.

    What this endpoint does:
      1. Fetches all pending contacts for the campaign.
      2. Creates one Vapi campaign with the full contact list.
         Each contact carries metadata.platform_campaign_id so the webhook
         can route completed calls back to this campaign.
      3. Marks all submitted contacts as 'dialling'.
      4. Stores the Vapi campaign ID on our campaign record.

    On failure (Vapi rejects the campaign), no contacts are marked dialling
    and the error is returned so the admin can retry.

    Only Octech admins can launch campaigns.
    """
    log.info(
        "Launch requested for campaign_id=%s by user sub=%s phone_number_id=%s",
        campaign_id, user.get("sub"), body.phone_number_id,
    )

    if user["org_role"] != "admin":
        raise HTTPException(status_code=403, detail="Only Octech admins can launch campaigns")

    campaign = await _get_campaign(campaign_id, user, db)

    if campaign.status == "paused":
        raise HTTPException(
            status_code=400,
            detail="This campaign is paused. Resume it before launching new calls.",
        )
    if campaign.status == "cancelled":
        raise HTTPException(
            status_code=400,
            detail="This campaign has been permanently cancelled and cannot launch new calls.",
        )

    if not campaign.vapi_assistant_id:
        raise HTTPException(
            status_code=400,
            detail="No Vapi assistant linked. Push to Vapi first before launching.",
        )

    # Determine the phone number to dial from: prefer the campaign's configured
    # number, fall back to the body override, then the hardcoded POC default.
    phone_number_id = (
        campaign.vapi_phone_number_id
        or body.phone_number_id
        or POC_PHONE_NUMBER_ID
    )

    # Fetch all pending contacts for this campaign
    query = (
        select(Contact)
        .where(Contact.campaign_id == campaign.id, Contact.status == "pending")
        .order_by(Contact.created_at)
    )
    if body.limit:
        query = query.limit(body.limit)

    result = await db.execute(query)
    pending: list[Contact] = list(result.scalars().all())

    if not pending:
        return {
            "message": "No pending contacts to call",
            "launched": 0,
        }

    log.info(
        "Submitting %d contacts to Vapi campaign for campaign_id=%s assistant=%s phone_number=%s",
        len(pending), campaign_id, campaign.vapi_assistant_id, phone_number_id,
    )

    # Build the calling window schedule plan from campaign settings.
    # Returns None if no window is configured (Vapi starts immediately).
    # Raises 400 if today is not a permitted calling day.
    try:
        schedule_plan = _build_schedule_plan(campaign.settings or {})
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))

    # Build the contact list for Vapi — E.164 numbers with display names
    contact_payloads = [
        {"number": c.phone_number, "name": c.name or ""}
        for c in pending
    ]

    # Submit to Vapi. Raises VapiError if Vapi rejects the request — no contacts
    # are marked dialling until we have confirmation the campaign was accepted.
    try:
        vapi_campaign = await create_vapi_campaign(
            name=campaign.name,
            assistant_id=campaign.vapi_assistant_id,
            phone_number_id=phone_number_id,
            contacts=contact_payloads,
            platform_campaign_id=str(campaign.id),
            schedule_plan=schedule_plan,
        )
    except VapiError as exc:
        log.error(
            "Vapi campaign creation failed for campaign_id=%s: status=%s body=%s",
            campaign_id, exc.status, exc.body,
        )
        raise HTTPException(
            status_code=502,
            detail=f"Vapi rejected the campaign: {exc.body}",
        )

    vapi_campaign_id = vapi_campaign.get("id")

    # Persist the Vapi campaign ID and mark all submitted contacts as dialling.
    # Vapi will call each contact and fire our webhook when each call ends.
    campaign.vapi_campaign_id = vapi_campaign_id
    campaign.status = "running"

    for contact in pending:
        contact.status = "dialling"

    write_audit(db, organisation_id=campaign.organisation_id, user=user,
                action="campaign.launch", entity_type="campaign",
                entity_id=str(campaign.id), entity_name=campaign.name,
                details={"contacts_submitted": len(pending), "vapi_campaign_id": vapi_campaign_id})
    await db.commit()

    log.info(
        "Launch complete campaign_id=%s vapi_campaign_id=%s contacts_submitted=%d",
        campaign_id, vapi_campaign_id, len(pending),
    )

    return {
        "message": f"Campaign submitted to Vapi with {len(pending)} contacts",
        "vapi_campaign_id": vapi_campaign_id,
        "launched": len(pending),
    }


# ─────────────────────────────────────────────────────────────────────────────
# POST /campaigns/{id}/contacts/reset — reset stuck contacts back to pending
# ─────────────────────────────────────────────────────────────────────────────

class ResetOptions(BaseModel):
    # Which statuses to reset back to pending.
    # Default: dialling only (stuck from a previous launch where the webhook didn't fire).
    # Pass ["dialling", "failed"] to also retry contacts that errored during launch.
    statuses: list[str] = ["dialling", "failed"]


@router.post("/{campaign_id}/contacts/reset")
async def reset_contacts(
    campaign_id: str,
    body: ResetOptions = ResetOptions(),
    db: AsyncSession = Depends(get_db),
    user: dict = Depends(get_current_user),
):
    """
    Resets contacts from stuck states back to 'pending' so they can be picked
    up by the next launch.

    The most common use case is contacts stuck in 'dialling' — this happens
    when a launch fires successfully but the Vapi webhook never arrives to
    update the contact status (e.g. the backend is running on localhost and
    Vapi cannot reach it).

    Only Octech admins can reset contacts.
    """
    log.info(
        "Contact reset requested for campaign_id=%s statuses=%s by user sub=%s",
        campaign_id, body.statuses, user.get("sub"),
    )

    if user["org_role"] != "admin":
        raise HTTPException(status_code=403, detail="Only Octech admins can reset contacts")

    # Validate that only safe statuses are requested — never allow resetting 'called' or 'skipped'
    allowed = {"dialling", "failed"}
    invalid = set(body.statuses) - allowed
    if invalid:
        raise HTTPException(
            status_code=400,
            detail=f"Cannot reset contacts with status: {invalid}. Only 'dialling' and 'failed' are allowed.",
        )

    campaign = await _get_campaign(campaign_id, user, db)

    result = await db.execute(
        select(Contact).where(
            Contact.campaign_id == campaign.id,
            Contact.status.in_(body.statuses),
        )
    )
    contacts = result.scalars().all()

    for contact in contacts:
        contact.status = "pending"
        contact.vapi_call_id = None   # Clear the old call ID — it is no longer valid
        contact.skip_reason = None

    await db.commit()

    log.info(
        "Reset %d contacts to pending for campaign_id=%s",
        len(contacts), campaign_id,
    )

    return {
        "message": f"Reset {len(contacts)} contact(s) to pending",
        "reset": len(contacts),
    }


