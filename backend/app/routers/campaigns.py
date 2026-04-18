# routers/campaigns.py
# ─────────────────────────────────────────────────────────────────────────────
# Handles API routes for campaigns.
#
# GET    /campaigns                        — list all campaigns the user can see
# GET    /campaigns/{id}                   — full details + settings for one campaign
# PATCH  /campaigns/{id}/settings          — update agent/voice/compliance settings
#                                            also auto-pushes to Vapi if assistant exists
# POST   /campaigns/{id}/push-to-vapi      — create/update the Vapi assistant from settings
# POST   /campaigns/{id}/sync-from-vapi    — pull missing calls from Vapi API
# POST   /campaigns/{id}/knowledge-base    — upload a knowledge base file for Vapi
# DELETE /campaigns/{id}/knowledge-base    — remove the uploaded knowledge base file
# PATCH  /campaigns/{id}/vapi-assistant    — manually link a Vapi assistant ID
#
# Access control rule (enforced on every endpoint):
#   Octech admin (org_role == "admin") → sees ALL campaigns across all orgs
#   Client user  (org_role == "client") → sees ONLY their own org's campaigns
#
# Only admins (Octech or org admin) can save settings or upload files.
# Analysts (user_role == "analyst") get settings in read-only mode.
# ─────────────────────────────────────────────────────────────────────────────

import os
import uuid
import logging
from fastapi import APIRouter, Depends, HTTPException, UploadFile, File
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import select, func
from pydantic import BaseModel
from typing import Optional
from app.database import get_db
from app.models import Campaign, Organisation, Call
from app.dependencies import get_current_user
from app.audit import write_audit
from app.vapi_client import create_assistant, update_assistant, fetch_calls, upload_file_to_vapi, configure_inbound_phone_number, end_vapi_campaign, VapiError
from app.routers.webhooks import (
    UNANSWERED_REASONS, _parse_messages, _compute_duration, _parse_timestamp
)

# Directory where knowledge base files are stored on disk.
# Lives at <project_root>/uploads/knowledge_base/<campaign_id>/<filename>
# In production this would be replaced by object storage (S3/GCS).
UPLOADS_DIR = os.path.join(
    os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))),
    "uploads", "knowledge_base"
)

log = logging.getLogger("octech.campaigns")
router = APIRouter()


# ─────────────────────────────────────────────────────────────────────────────
# Pydantic schema for the settings PATCH body
# All fields are optional — only send the ones you want to change.
# ─────────────────────────────────────────────────────────────────────────────

class VapiAssistantUpdate(BaseModel):
    # The Vapi assistant ID to link to this campaign.
    # Found in the Vapi dashboard on the assistant's detail page.
    vapi_assistant_id: str


class CampaignSettingsUpdate(BaseModel):
    # Agent identity
    agent_name: Optional[str] = None           # Name the AI uses, e.g. "Maya"
    first_message: Optional[str] = None        # Opening line the agent says
    system_prompt: Optional[str] = None        # Full personality/instruction prompt

    # Voice configuration
    voice_speed: Optional[float] = None        # 0.6 (slow) to 1.5 (fast), default 1.0
    voice_volume: Optional[float] = None       # 0.5 (quiet) to 2.0 (loud), default 1.0

    # Call behaviour
    max_call_duration: Optional[int] = None    # Seconds before auto-hangup, e.g. 600 = 10 mins
    voicemail_detection: Optional[bool] = None # If True, hang up when voicemail is detected

    # Calling window — Vapi enforces these via SchedulePlan at launch time.
    # calling_days is a list of lowercase day names, e.g. ["monday","tuesday","friday"].
    # calling_start_time / calling_end_time are "HH:MM" strings in calling_timezone.
    calling_days: Optional[list[str]] = None
    calling_start_time: Optional[str] = None   # "HH:MM", e.g. "09:00"
    calling_end_time: Optional[str] = None     # "HH:MM", e.g. "17:00"
    calling_timezone: Optional[str] = None     # IANA tz, e.g. "Africa/Kampala"

    # Compliance
    recording_enabled: Optional[bool] = None   # Whether to record calls (stored via Vapi webhook)
    recording_format: Optional[str] = None     # "mp3" or "wav;l16"
    opt_out_phrase: Optional[str] = None       # Phrase customer says to stop all future calls


# ─────────────────────────────────────────────────────────────────────────────
# Helper — check campaign access (reused by GET and PATCH)
# ─────────────────────────────────────────────────────────────────────────────

async def _get_campaign_or_404(campaign_id: str, user: dict, db: AsyncSession) -> tuple:
    """
    Fetches the campaign and its org name. Raises 404 if not found, 403 if the
    calling user's org does not own this campaign.
    Returns (campaign, org_name) tuple.
    """
    result = await db.execute(
        select(Campaign, Organisation.name.label("org_name"))
        .join(Organisation, Campaign.organisation_id == Organisation.id)
        .where(Campaign.id == uuid.UUID(campaign_id))
    )
    row = result.one_or_none()

    if not row:
        log.warning("Campaign id=%s not found", campaign_id)
        raise HTTPException(status_code=404, detail="Campaign not found")

    campaign, org_name = row

    # Client users can only access campaigns belonging to their own org
    if user["org_role"] != "admin" and str(campaign.organisation_id) != user["org_id"]:
        log.warning(
            "Forbidden: user org=%s tried to access campaign belonging to org=%s",
            user["org_id"], campaign.organisation_id
        )
        raise HTTPException(status_code=403, detail="Access denied")

    return campaign, org_name


# ─────────────────────────────────────────────────────────────────────────────
# POST /campaigns — create a new campaign
# ─────────────────────────────────────────────────────────────────────────────

class CampaignCreate(BaseModel):
    # Campaign display name shown everywhere in the platform
    name: str
    # The product or service being promoted (e.g. "Home Ownership Mortgage")
    product: Optional[str] = None
    # Optional longer description of the campaign's goals
    description: Optional[str] = None


@router.post("")
async def create_campaign(
    body: CampaignCreate,
    db: AsyncSession = Depends(get_db),
    user: dict = Depends(get_current_user),
):
    """
    Creates a new campaign for the calling user's organisation.
    Analysts cannot create campaigns — only org admins and Octech admins.

    After creation the client fills in settings (agent name, prompt, etc.) and
    Octech admin then pushes to Vapi to create the AI assistant.
    """
    log.info("Create campaign request by user sub=%s org_id=%s", user.get("sub"), user.get("org_id"))

    if user.get("user_role") == "analyst":
        raise HTTPException(status_code=403, detail="Analysts cannot create campaigns")

    # Determine which org this campaign belongs to.
    # Octech admin creating on behalf of a client must send the org explicitly — for now
    # we assign to the calling user's own org (admins can edit via DB if needed).
    org_id = uuid.UUID(user["org_id"])

    campaign = Campaign(
        organisation_id=org_id,
        name=body.name.strip(),
        product=body.product.strip() if body.product else None,
        description=body.description.strip() if body.description else None,
        status="draft",   # New campaigns start as draft until launched
        settings={},
    )
    db.add(campaign)
    await db.commit()
    await db.refresh(campaign)

    log.info("Campaign created id=%s name=%s org_id=%s", campaign.id, campaign.name, org_id)

    return {
        "id": str(campaign.id),
        "name": campaign.name,
        "product": campaign.product,
        "description": campaign.description,
        "status": campaign.status,
        "org_id": str(org_id),
        "created_at": campaign.created_at,
    }


# ─────────────────────────────────────────────────────────────────────────────
# GET /campaigns — list all accessible campaigns
# ─────────────────────────────────────────────────────────────────────────────

@router.get("")
async def list_campaigns(
    db: AsyncSession = Depends(get_db),
    user: dict = Depends(get_current_user),
):
    """
    Returns all campaigns the current user is allowed to see.
    Includes aggregate stats (answered call count, total cost) per campaign.
    Does NOT include the full settings object here to keep the list response light.
    """
    log.info("Listing campaigns for user sub=%s org_role=%s", user.get("sub"), user.get("org_role"))

    query = (
        select(Campaign, Organisation.name.label("org_name"))
        .join(Organisation, Campaign.organisation_id == Organisation.id)
        # Hide archived campaigns — they still exist in the database but are not shown
        .where(Campaign.status != "archived")
    )

    # Restrict client users to their own org's campaigns only
    if user["org_role"] != "admin":
        query = query.where(Campaign.organisation_id == uuid.UUID(user["org_id"]))

    result = await db.execute(query)
    rows = result.all()

    out = []
    for campaign, org_name in rows:
        # Aggregate: total calls and total cost for this campaign
        stats = await db.execute(
            select(
                func.count().label("total"),
                func.sum(Call.cost_usd).label("total_cost"),
            ).where(Call.campaign_id == campaign.id)
        )
        s = stats.one()

        # Count answered calls separately
        answered = await db.execute(
            select(func.count()).where(
                Call.campaign_id == campaign.id,
                Call.status == "answered"
            )
        )

        out.append({
            "id": str(campaign.id),
            "name": campaign.name,
            "product": campaign.product,
            "status": campaign.status,
            "total_contacts": campaign.total_contacts,
            "calls_answered": answered.scalar(),
            "calls_total": s.total,           # Total calls ingested (answered + unanswered)
            "total_cost": round(s.total_cost or 0, 2),
            "started_at": campaign.started_at,
            "completed_at": campaign.completed_at,
            "org_name": org_name,
            "org_id": str(campaign.organisation_id),
            "vapi_assistant_id": campaign.vapi_assistant_id,  # Null until set by admin
            "created_at": campaign.created_at,
        })

    log.info("Returning %d campaigns", len(out))
    return out


# ─────────────────────────────────────────────────────────────────────────────
# GET /campaigns/{id} — full campaign detail including settings
# ─────────────────────────────────────────────────────────────────────────────

@router.get("/{campaign_id}")
async def get_campaign(
    campaign_id: str,
    db: AsyncSession = Depends(get_db),
    user: dict = Depends(get_current_user),
):
    """
    Returns full campaign details including the settings JSON object.
    The settings object drives the Settings tab on the frontend.
    """
    log.info("Fetching campaign id=%s for user sub=%s", campaign_id, user.get("sub"))

    campaign, org_name = await _get_campaign_or_404(campaign_id, user, db)

    return {
        "id": str(campaign.id),
        "name": campaign.name,
        "product": campaign.product,
        "description": campaign.description,
        "status": campaign.status,
        "total_contacts": campaign.total_contacts,
        "started_at": campaign.started_at,
        "completed_at": campaign.completed_at,
        "org_name": org_name,
        "vapi_assistant_id": campaign.vapi_assistant_id,
        "vapi_campaign_id": campaign.vapi_campaign_id,
        # Return the full settings object for the Settings tab
        "settings": campaign.settings or {},
    }


# ─────────────────────────────────────────────────────────────────────────────
# PATCH /campaigns/{id}/settings — update campaign settings
# ─────────────────────────────────────────────────────────────────────────────

@router.patch("/{campaign_id}/settings")
async def update_campaign_settings(
    campaign_id: str,
    body: CampaignSettingsUpdate,
    db: AsyncSession = Depends(get_db),
    user: dict = Depends(get_current_user),
):
    """
    Merges the submitted fields into the campaign's settings JSONB object.
    Only admin users (Octech or org admin) can save. Analysts are blocked.

    Uses a merge approach — only the fields you send get updated.
    Fields you don't send stay unchanged.
    """
    log.info("Settings update request for campaign_id=%s by user sub=%s role=%s",
             campaign_id, user.get("sub"), user.get("user_role"))

    # Block analysts from saving — they can view settings but not change them
    if user.get("user_role") == "analyst":
        log.warning("Analyst user sub=%s tried to update settings", user.get("sub"))
        raise HTTPException(status_code=403, detail="Analysts cannot modify campaign settings")

    campaign, _ = await _get_campaign_or_404(campaign_id, user, db)

    # Build the updated settings by merging existing settings with the new values.
    # exclude_none=True means fields the caller didn't send are ignored (not set to null).
    incoming = body.model_dump(exclude_none=True)

    if not incoming:
        raise HTTPException(status_code=400, detail="No settings fields provided")

    # Start from the existing settings and overlay the new values
    current_settings = campaign.settings or {}
    updated_settings = {**current_settings, **incoming}

    log.debug("Merging settings: existing=%s incoming=%s", current_settings, incoming)

    campaign.settings = updated_settings

    # SQLAlchemy does not detect in-place JSONB mutation — we must flag it as changed
    from sqlalchemy.orm.attributes import flag_modified
    flag_modified(campaign, "settings")

    write_audit(db, organisation_id=campaign.organisation_id, user=user,
                action="campaign.settings_update", entity_type="campaign",
                entity_id=str(campaign.id), entity_name=campaign.name,
                details={"fields_updated": list(incoming.keys())})
    await db.commit()
    await db.refresh(campaign)

    log.info("Settings saved for campaign_id=%s", campaign_id)

    # Auto-push to Vapi if this campaign already has a linked assistant.
    # This keeps the Vapi assistant in sync whenever settings change — the client
    # does not need to manually push after every settings update.
    vapi_synced = False
    if campaign.vapi_assistant_id:
        try:
            await update_assistant(campaign.vapi_assistant_id, campaign.settings, campaign.name)
            vapi_synced = True
            log.info("Auto-pushed updated settings to Vapi assistant id=%s", campaign.vapi_assistant_id)
        except VapiError as e:
            # Log the failure but do not block the settings save — the settings
            # are stored in our database regardless of whether Vapi accepted them.
            log.error("Auto-push to Vapi failed for campaign_id=%s: %s", campaign_id, e)

    return {
        "message": "Settings saved successfully",
        "settings": campaign.settings,
        "vapi_synced": vapi_synced,  # Frontend uses this to show a sync status indicator
    }


# ─────────────────────────────────────────────────────────────────────────────
# POST /campaigns/{id}/knowledge-base — upload a knowledge base file
# ─────────────────────────────────────────────────────────────────────────────

@router.post("/{campaign_id}/knowledge-base")
async def upload_knowledge_base(
    campaign_id: str,
    file: UploadFile = File(...),
    db: AsyncSession = Depends(get_db),
    user: dict = Depends(get_current_user),
):
    """
    Uploads a knowledge base file for the campaign.

    Three things happen:
      1. File is saved to local disk as a backup.
      2. File content is stored in settings["knowledge_base_content"] so it is
         injected into the Vapi assistant's system prompt on every push.
      3. File is uploaded to Vapi's Files API so it appears in the dashboard.

    If the campaign already has a linked Vapi assistant, it is updated immediately
    so the knowledge base takes effect on the next call without a manual Push.
    """
    log.info("Knowledge base upload for campaign_id=%s filename=%s", campaign_id, file.filename)

    if user.get("user_role") == "analyst":
        raise HTTPException(status_code=403, detail="Analysts cannot upload files")

    campaign, _ = await _get_campaign_or_404(campaign_id, user, db)

    campaign_dir = os.path.join(UPLOADS_DIR, campaign_id)
    os.makedirs(campaign_dir, exist_ok=True)

    current_settings = campaign.settings or {}

    # Remove the old local file if one exists
    existing_filename = current_settings.get("knowledge_base_filename")
    if existing_filename:
        old_path = os.path.join(campaign_dir, existing_filename)
        if os.path.exists(old_path):
            os.remove(old_path)

    # Read the uploaded file
    contents = await file.read()
    safe_filename = os.path.basename(file.filename)
    file_path = os.path.join(campaign_dir, safe_filename)

    # Save locally
    with open(file_path, "wb") as f:
        f.write(contents)

    log.info("Saved knowledge base file locally: %s (%d bytes)", file_path, len(contents))

    # Decode content for injection into the system prompt
    try:
        kb_text = contents.decode("utf-8-sig")
    except UnicodeDecodeError:
        kb_text = contents.decode("latin-1")

    # Upload to Vapi Files API so it appears in the dashboard
    vapi_file_id = None
    try:
        vapi_file_id = await upload_file_to_vapi(contents, safe_filename)
        log.info("Knowledge base uploaded to Vapi files: id=%s", vapi_file_id)
    except VapiError as e:
        # Not fatal — the content is still injected via the system prompt
        log.warning("Vapi file upload failed (non-fatal): %s", e)

    # Store filename, content, and Vapi file ID in settings
    updated_settings = {
        **current_settings,
        "knowledge_base_filename": safe_filename,
        "knowledge_base_content": kb_text,
        "knowledge_base_vapi_file_id": vapi_file_id,
    }
    campaign.settings = updated_settings
    from sqlalchemy.orm.attributes import flag_modified
    flag_modified(campaign, "settings")
    await db.commit()
    await db.refresh(campaign)

    # Auto-push to Vapi if the assistant already exists so the KB is live immediately
    vapi_synced = False
    if campaign.vapi_assistant_id:
        try:
            await update_assistant(campaign.vapi_assistant_id, campaign.settings, campaign.name)
            vapi_synced = True
            log.info("Auto-pushed knowledge base to Vapi assistant id=%s", campaign.vapi_assistant_id)
        except VapiError as e:
            log.error("Auto-push after KB upload failed: %s", e)

    return {
        "message": "Knowledge base uploaded successfully",
        "filename": safe_filename,
        "size_bytes": len(contents),
        "vapi_file_id": vapi_file_id,
        "vapi_synced": vapi_synced,
    }


# ─────────────────────────────────────────────────────────────────────────────
# DELETE /campaigns/{id}/knowledge-base — remove the knowledge base file
# ─────────────────────────────────────────────────────────────────────────────

@router.delete("/{campaign_id}/knowledge-base")
async def delete_knowledge_base(
    campaign_id: str,
    db: AsyncSession = Depends(get_db),
    user: dict = Depends(get_current_user),
):
    """
    Removes the knowledge base file for the campaign — both the file on disk
    and the reference in campaign settings.
    """
    log.info("Knowledge base delete for campaign_id=%s", campaign_id)

    if user.get("user_role") == "analyst":
        raise HTTPException(status_code=403, detail="Analysts cannot modify files")

    campaign, _ = await _get_campaign_or_404(campaign_id, user, db)

    current_settings = campaign.settings or {}
    existing_filename = current_settings.get("knowledge_base_filename")

    if not existing_filename:
        raise HTTPException(status_code=404, detail="No knowledge base file found for this campaign")

    # Delete the file from disk
    campaign_dir = os.path.join(UPLOADS_DIR, campaign_id)
    file_path = os.path.join(campaign_dir, existing_filename)
    if os.path.exists(file_path):
        os.remove(file_path)
        log.info("Deleted knowledge base file: %s", file_path)

    # Remove all KB-related keys from settings so the next push doesn't inject stale content
    kb_keys = {"knowledge_base_filename", "knowledge_base_content", "knowledge_base_vapi_file_id"}
    updated_settings = {k: v for k, v in current_settings.items() if k not in kb_keys}
    campaign.settings = updated_settings
    from sqlalchemy.orm.attributes import flag_modified
    flag_modified(campaign, "settings")

    await db.commit()

    return {"message": "Knowledge base file removed"}


# ─────────────────────────────────────────────────────────────────────────────
# PATCH /campaigns/{id}/vapi-assistant — link a Vapi assistant to a campaign
# ─────────────────────────────────────────────────────────────────────────────

@router.patch("/{campaign_id}/vapi-assistant")
async def set_vapi_assistant(
    campaign_id: str,
    body: VapiAssistantUpdate,
    db: AsyncSession = Depends(get_db),
    user: dict = Depends(get_current_user),
):
    """
    Links a Vapi assistant ID to a campaign.

    Once set, incoming webhook calls from Vapi that include this campaign's
    platform_campaign_id in their metadata will be stored against this campaign.

    Only Octech admins can set this — client users never need to touch Vapi IDs.
    """
    log.info(
        "Setting vapi_assistant_id=%s on campaign_id=%s by user sub=%s",
        body.vapi_assistant_id, campaign_id, user.get("sub")
    )

    # Only Octech admins should be linking Vapi assistants — not bank users
    if user.get("org_role") != "admin":
        raise HTTPException(status_code=403, detail="Only Octech admins can link Vapi assistants")

    campaign, org_name = await _get_campaign_or_404(campaign_id, user, db)

    campaign.vapi_assistant_id = body.vapi_assistant_id.strip()
    await db.commit()
    await db.refresh(campaign)

    log.info("Linked vapi_assistant_id=%s to campaign_id=%s", campaign.vapi_assistant_id, campaign_id)

    return {
        "message": "Vapi assistant linked successfully",
        "campaign_id": str(campaign.id),
        "vapi_assistant_id": campaign.vapi_assistant_id,
    }


# ─────────────────────────────────────────────────────────────────────────────
# POST /campaigns/{id}/push-to-vapi — create or update the Vapi assistant
# ─────────────────────────────────────────────────────────────────────────────

@router.post("/{campaign_id}/push-to-vapi")
async def push_to_vapi(
    campaign_id: str,
    db: AsyncSession = Depends(get_db),
    user: dict = Depends(get_current_user),
):
    """
    Creates or updates the Vapi assistant for this campaign using its saved settings.

    - If no Vapi assistant exists yet: calls the Vapi API to create one, then
      saves the returned assistant ID on the campaign automatically.
    - If an assistant already exists: pushes the latest settings to update it.

    Only Octech admins can push to Vapi — client users configure their settings
    in our platform and Octech handles the Vapi side.
    """
    log.info("Push to Vapi requested for campaign_id=%s by user sub=%s", campaign_id, user.get("sub"))

    if user.get("org_role") != "admin":
        raise HTTPException(status_code=403, detail="Only Octech admins can push campaigns to Vapi")

    campaign, org_name = await _get_campaign_or_404(campaign_id, user, db)

    if not campaign.settings:
        raise HTTPException(
            status_code=400,
            detail="Campaign has no settings configured. Ask the client to fill in their campaign settings first."
        )

    try:
        if campaign.vapi_assistant_id:
            # Assistant already exists — update it with the latest settings
            log.info("Updating existing Vapi assistant id=%s", campaign.vapi_assistant_id)
            result = await update_assistant(campaign.vapi_assistant_id, campaign.settings, campaign.name)
            action = "updated"
        else:
            # No assistant yet — create a new one
            log.info("Creating new Vapi assistant for campaign_id=%s", campaign_id)
            result = await create_assistant(campaign.settings, campaign.name)
            # Save the returned Vapi assistant ID so future pushes update instead of create
            campaign.vapi_assistant_id = result["id"]
            await db.commit()
            await db.refresh(campaign)
            action = "created"

    except VapiError as e:
        log.error("Push to Vapi failed for campaign_id=%s: %s", campaign_id, e)
        raise HTTPException(
            status_code=502,  # 502 Bad Gateway — the upstream (Vapi) rejected our request
            detail=f"Vapi rejected the request (status {e.status}). Check your VAPI_API_KEY and campaign settings."
        )

    log.info("Vapi assistant %s successfully for campaign_id=%s assistant_id=%s", action, campaign_id, result.get("id"))

    return {
        "message": f"Vapi assistant {action} successfully",
        "action": action,
        "vapi_assistant_id": result["id"],
        "vapi_assistant_name": result.get("name"),
    }


# ─────────────────────────────────────────────────────────────────────────────
# POST /campaigns/{id}/sync-from-vapi — pull missing calls from Vapi API
# ─────────────────────────────────────────────────────────────────────────────

@router.post("/{campaign_id}/sync-from-vapi")
async def sync_from_vapi(
    campaign_id: str,
    db: AsyncSession = Depends(get_db),
    user: dict = Depends(get_current_user),
):
    """
    Fetches all calls from the Vapi API for this campaign and imports any that
    are missing from our database.

    This is a safety net for calls the webhook may have missed — for example
    if the backend was temporarily unavailable when a call ended. It is
    idempotent: running it multiple times will not create duplicates because
    each call is identified by its unique vapi_call_id.

    Only Octech admins can trigger a manual sync.
    """
    log.info("Sync from Vapi requested for campaign_id=%s by user sub=%s", campaign_id, user.get("sub"))

    if user.get("org_role") != "admin":
        raise HTTPException(status_code=403, detail="Only Octech admins can trigger a Vapi sync")

    campaign, _ = await _get_campaign_or_404(campaign_id, user, db)

    if not campaign.vapi_assistant_id:
        raise HTTPException(
            status_code=400,
            detail="No Vapi assistant linked to this campaign. Push to Vapi first."
        )

    # Fetch all calls from Vapi for this assistant
    try:
        vapi_calls = await fetch_calls(campaign.vapi_assistant_id)
    except VapiError as e:
        log.error("Vapi fetch_calls failed for campaign_id=%s: %s", campaign_id, e)
        raise HTTPException(
            status_code=502,
            detail=f"Could not fetch calls from Vapi (status {e.status}). Check your VAPI_API_KEY."
        )

    imported = 0
    skipped = 0
    agent_name = (campaign.settings or {}).get("agent_name", "Agent")

    for call_data in vapi_calls:
        vapi_call_id = call_data.get("id")

        # Skip calls with no ID — should not happen but guard anyway
        if not vapi_call_id:
            continue

        # Check for existing record — skip if already imported (idempotency)
        existing = await db.execute(
            select(Call).where(Call.vapi_call_id == vapi_call_id)
        )
        if existing.scalar_one_or_none():
            skipped += 1
            continue

        # Determine status and outcome using the same logic as the webhook endpoint.
        # fetch_calls() returns call.dict() from the SDK — field names are snake_case.
        ended_reason = call_data.get("ended_reason") or ""
        is_unanswered = ended_reason in UNANSWERED_REASONS
        status = "unanswered" if is_unanswered else "answered"

        analysis   = call_data.get("analysis") or {}
        # Vapi returns analysis as a raw dict with camelCase keys (structuredData),
        # not snake_case — the SDK only converts top-level Call fields, not nested dicts.
        structured = analysis.get("structuredData") or analysis.get("structured_data") or {}
        artifact   = call_data.get("artifact") or {}

        if is_unanswered:
            outcome, sentiment, lead_score, duration_seconds = "unanswered", None, None, None
        else:
            outcome   = structured.get("outcome")
            sentiment = structured.get("sentiment")
            raw_score = structured.get("lead_score")
            lead_score = int(raw_score) if raw_score is not None else None
            duration_seconds = _compute_duration(call_data)

        # Contact info lives in call.customer for outbound calls
        customer     = call_data.get("customer") or {}
        metadata     = call_data.get("metadata") or {}
        contact_name = customer.get("name") or metadata.get("contact_name")
        phone_number = customer.get("number") or metadata.get("phone_number")

        # artifact is a raw Vapi dict — keys are camelCase from the API
        messages   = artifact.get("messages") or []
        transcript = _parse_messages(messages, agent_name) if messages else None

        new_call = Call(
            organisation_id     = campaign.organisation_id,
            campaign_id         = campaign.id,
            vapi_call_id        = vapi_call_id,
            contact_name        = contact_name,
            phone_number        = phone_number,
            status              = status,
            outcome             = outcome,
            duration_seconds    = duration_seconds,
            cost_usd            = call_data.get("cost"),
            transcript          = transcript,
            summary             = analysis.get("summary"),
            sentiment           = sentiment,
            lead_score          = lead_score,
            called_at           = _parse_timestamp(call_data.get("started_at")),
            recording_url       = artifact.get("recordingUrl") or artifact.get("recording_url"),
            stereo_recording_url= artifact.get("stereoRecordingUrl") or artifact.get("stereo_recording_url"),
            analysis_data       = structured if structured else None,
        )
        db.add(new_call)
        imported += 1

    # Commit all newly imported calls in a single transaction
    if imported > 0:
        await db.commit()

    log.info(
        "Sync complete for campaign_id=%s: imported=%d skipped=%d total_vapi=%d",
        campaign_id, imported, skipped, len(vapi_calls)
    )

    return {
        "message": f"Sync complete. Imported {imported} new call(s), {skipped} already existed.",
        "total_from_vapi": len(vapi_calls),
        "imported": imported,
        "skipped": skipped,
    }


# ─────────────────────────────────────────────────────────────────────────────
# PATCH /campaigns/{id}/archive — soft-delete a campaign
# ─────────────────────────────────────────────────────────────────────────────

@router.patch("/{campaign_id}/archive")
async def archive_campaign(
    campaign_id: str,
    db: AsyncSession = Depends(get_db),
    user: dict = Depends(get_current_user),
):
    """
    Soft-deletes a campaign by setting its status to 'archived'.
    The campaign and all its call data are preserved in the database.
    Archived campaigns are hidden from the campaigns list.

    Analysts cannot archive campaigns.
    """
    log.info("Archive campaign request for campaign_id=%s by user sub=%s", campaign_id, user.get("sub"))

    if user.get("user_role") == "analyst":
        raise HTTPException(status_code=403, detail="Analysts cannot archive campaigns")

    campaign, _ = await _get_campaign_or_404(campaign_id, user, db)

    if campaign.status == "archived":
        raise HTTPException(status_code=400, detail="Campaign is already archived")

    campaign.status = "archived"
    write_audit(db, organisation_id=campaign.organisation_id, user=user,
                action="campaign.archive", entity_type="campaign",
                entity_id=str(campaign.id), entity_name=campaign.name)
    await db.commit()

    log.info("Campaign id=%s archived by user sub=%s", campaign_id, user.get("sub"))

    return {"message": "Campaign archived successfully", "campaign_id": campaign_id}


# ─────────────────────────────────────────────────────────────────────────────
# POST /campaigns/{id}/pause — halt new launches without losing pending contacts
# ─────────────────────────────────────────────────────────────────────────────

@router.post("/{campaign_id}/pause")
async def pause_campaign(
    campaign_id: str,
    db: AsyncSession = Depends(get_db),
    user: dict = Depends(get_current_user),
):
    """
    Pauses a running or draft campaign.

    Setting status to 'paused' blocks any further call launches. Contacts that
    are already dialling continue — the webhook will still record their outcomes.
    Pending contacts remain in the database untouched and can be relaunched after
    the campaign is resumed.

    Analysts are blocked — only org admins and Octech admins can pause.
    """
    if user.get("user_role") == "analyst":
        raise HTTPException(status_code=403, detail="Analysts cannot modify campaign status")

    campaign, _ = await _get_campaign_or_404(campaign_id, user, db)

    # Paused and cancelled/archived campaigns cannot be paused again
    if campaign.status in ("paused", "cancelled", "archived"):
        raise HTTPException(
            status_code=400,
            detail=f"Cannot pause a campaign with status '{campaign.status}'.",
        )

    # Tell Vapi to stop scheduling new calls for this campaign. In-flight calls
    # that Vapi has already started will complete normally and their webhooks will
    # still fire. Contacts that Vapi has not yet called remain 'dialling' in our
    # DB — an admin can reset them to 'pending' and relaunch after resuming.
    if campaign.vapi_campaign_id:
        try:
            await end_vapi_campaign(campaign.vapi_campaign_id)
        except VapiError as exc:
            # Log but do not fail — a 400 usually means Vapi already ended it.
            # We still want to set our status to paused regardless.
            log.warning(
                "end_vapi_campaign returned error while pausing campaign_id=%s vapi_id=%s: %s",
                campaign_id, campaign.vapi_campaign_id, exc,
            )

    campaign.status = "paused"
    write_audit(db, organisation_id=campaign.organisation_id, user=user,
                action="campaign.pause", entity_type="campaign",
                entity_id=str(campaign.id), entity_name=campaign.name)
    await db.commit()

    log.info("Campaign id=%s paused by user sub=%s", campaign_id, user.get("sub"))

    return {"message": "Campaign paused successfully", "campaign_id": campaign_id, "status": "paused"}


# ─────────────────────────────────────────────────────────────────────────────
# POST /campaigns/{id}/resume — re-enable launching after a pause
# ─────────────────────────────────────────────────────────────────────────────

@router.post("/{campaign_id}/resume")
async def resume_campaign(
    campaign_id: str,
    db: AsyncSession = Depends(get_db),
    user: dict = Depends(get_current_user),
):
    """
    Resumes a paused campaign.

    Sets status back to 'running'. Does not automatically fire calls — the admin
    must click Launch again to call the remaining pending contacts.

    Analysts are blocked — only org admins and Octech admins can resume.
    """
    if user.get("user_role") == "analyst":
        raise HTTPException(status_code=403, detail="Analysts cannot modify campaign status")

    campaign, _ = await _get_campaign_or_404(campaign_id, user, db)

    if campaign.status != "paused":
        raise HTTPException(
            status_code=400,
            detail=f"Cannot resume a campaign with status '{campaign.status}'. Campaign must be paused.",
        )

    campaign.status = "running"
    write_audit(db, organisation_id=campaign.organisation_id, user=user,
                action="campaign.resume", entity_type="campaign",
                entity_id=str(campaign.id), entity_name=campaign.name)
    await db.commit()

    log.info("Campaign id=%s resumed by user sub=%s", campaign_id, user.get("sub"))

    return {"message": "Campaign resumed successfully", "campaign_id": campaign_id, "status": "running"}


# ─────────────────────────────────────────────────────────────────────────────
# POST /campaigns/{id}/cancel — permanently stop a campaign
# ─────────────────────────────────────────────────────────────────────────────

@router.post("/{campaign_id}/cancel")
async def cancel_campaign(
    campaign_id: str,
    db: AsyncSession = Depends(get_db),
    user: dict = Depends(get_current_user),
):
    """
    Permanently cancels a campaign.

    Sets status to 'cancelled'. No new calls can ever be launched.
    In-flight calls that are currently dialling will complete normally and
    their outcomes will be recorded via the webhook.
    Pending contacts remain in the database for auditing purposes.

    This action is irreversible — use pause if you want to restart later.
    Analysts are blocked — only org admins and Octech admins can cancel.
    """
    if user.get("user_role") == "analyst":
        raise HTTPException(status_code=403, detail="Analysts cannot modify campaign status")

    campaign, _ = await _get_campaign_or_404(campaign_id, user, db)

    if campaign.status in ("cancelled", "archived"):
        raise HTTPException(
            status_code=400,
            detail=f"Campaign is already {campaign.status}",
        )

    # Tell Vapi to stop all queued calls immediately. Same behaviour as pause —
    # in-flight calls complete, not-yet-dialled calls are dropped at Vapi's side.
    if campaign.vapi_campaign_id:
        try:
            await end_vapi_campaign(campaign.vapi_campaign_id)
        except VapiError as exc:
            log.warning(
                "end_vapi_campaign returned error while cancelling campaign_id=%s vapi_id=%s: %s",
                campaign_id, campaign.vapi_campaign_id, exc,
            )

    campaign.status = "cancelled"
    write_audit(db, organisation_id=campaign.organisation_id, user=user,
                action="campaign.cancel", entity_type="campaign",
                entity_id=str(campaign.id), entity_name=campaign.name)
    await db.commit()

    log.info("Campaign id=%s cancelled by user sub=%s", campaign_id, user.get("sub"))

    return {"message": "Campaign cancelled successfully", "campaign_id": campaign_id, "status": "cancelled"}


@router.patch("/{campaign_id}/unarchive")
async def unarchive_campaign(
    campaign_id: str,
    db: AsyncSession = Depends(get_db),
    user: dict = Depends(get_current_user),
):
    """Restores an archived campaign back to 'draft' status."""
    if user.get("user_role") == "analyst":
        raise HTTPException(status_code=403, detail="Analysts cannot restore campaigns")

    campaign, _ = await _get_campaign_or_404(campaign_id, user, db)

    if campaign.status != "archived":
        raise HTTPException(status_code=400, detail="Campaign is not archived")

    campaign.status = "draft"
    await db.commit()

    return {"message": "Campaign restored successfully", "campaign_id": campaign_id}


# ─────────────────────────────────────────────────────────────────────────────
# POST /campaigns/{id}/inbound — enable or disable inbound calls on a phone number
# ─────────────────────────────────────────────────────────────────────────────

class InboundConfig(BaseModel):
    # The Vapi phone number ID to configure (from GET /phone-numbers)
    phone_number_id: str
    # True to link this campaign's assistant; False to clear the link
    enable: bool


@router.post("/{campaign_id}/inbound")
async def configure_inbound(
    campaign_id: str,
    body: InboundConfig,
    db: AsyncSession = Depends(get_db),
    user: dict = Depends(get_current_user),
):
    """
    Enables or disables inbound call routing for this campaign on a Vapi phone number.

    When enabled, anyone calling that number is connected to this campaign's
    AI assistant. When disabled, the assistant is unlinked from the number.

    Requires the campaign to have a Vapi assistant already pushed (push-to-vapi first).
    Only Octech admins can configure phone number routing.
    """
    if user["org_role"] != "admin":
        raise HTTPException(status_code=403, detail="Only Octech admins can configure inbound calls")

    campaign, _ = await _get_campaign_or_404(campaign_id, user, db)

    if body.enable and not campaign.vapi_assistant_id:
        raise HTTPException(
            status_code=400,
            detail="No Vapi assistant linked to this campaign. Push to Vapi first.",
        )

    # Call Vapi to link or unlink the assistant from the phone number
    assistant_id = campaign.vapi_assistant_id if body.enable else None
    try:
        await configure_inbound_phone_number(body.phone_number_id, assistant_id)
    except VapiError as exc:
        raise HTTPException(status_code=502, detail=f"Vapi error: {exc.body}") from exc

    # Save the inbound configuration in campaign settings so the UI can reflect current state
    settings = dict(campaign.settings or {})
    settings["inbound_enabled"] = body.enable
    settings["inbound_phone_number_id"] = body.phone_number_id if body.enable else None
    campaign.settings = settings
    await db.commit()

    log.info(
        "Inbound %s for campaign_id=%s phone_number_id=%s by sub=%s",
        "enabled" if body.enable else "disabled",
        campaign_id, body.phone_number_id, user.get("sub"),
    )

    return {
        "message": f"Inbound calls {'enabled' if body.enable else 'disabled'} successfully",
        "inbound_enabled": body.enable,
        "phone_number_id": body.phone_number_id if body.enable else None,
    }
