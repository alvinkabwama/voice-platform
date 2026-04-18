# routers/inbound.py
# ─────────────────────────────────────────────────────────────────────────────
# All endpoints for the inbound call agent — the always-on receptionist that
# answers calls on the organisation's linked phone number indefinitely.
#
# Unlike campaigns (time-boxed outbound), inbound is one persistent agent per
# org. It has its own Vapi assistant, analysis plan, and analytics.
#
# Endpoints:
#   GET    /inbound/agent                      — get (or auto-create) the org's agent config
#   PATCH  /inbound/agent                      — save agent settings
#   POST   /inbound/agent/push-to-vapi         — create/update the Vapi assistant
#   GET    /inbound/agent/phone-numbers        — list Vapi phone numbers available
#   POST   /inbound/agent/configure-phone      — enable/disable inbound on a number
#   POST   /inbound/agent/knowledge-base       — upload knowledge base file
#   DELETE /inbound/agent/knowledge-base       — remove knowledge base file
#   GET    /inbound/analytics/summary          — aggregate call stats
#   GET    /inbound/analytics/advanced         — 8 deep-dive widgets
#   GET    /inbound/analytics/calls            — paginated call log
#
# Access control:
#   All users: read analytics and call log for their org
#   Org admins: edit agent settings
#   Octech admins: push to Vapi, configure phone numbers
#   Octech admins can also pass ?org_id= to manage another org's agent
# ─────────────────────────────────────────────────────────────────────────────

import uuid
import logging
from datetime import datetime, timezone

from fastapi import APIRouter, Depends, HTTPException, Query, UploadFile, File
from pydantic import BaseModel
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import select, func, cast, Float

from app.database import get_db
from app.models import InboundAgent, Call, Organisation
from app.dependencies import get_current_user
from app.vapi_client import (
    VapiError,
    create_inbound_assistant,
    update_inbound_assistant,
    configure_inbound_phone_number,
    upload_file_to_vapi,
)
import httpx
from app.config import settings

log = logging.getLogger("octech.inbound")
router = APIRouter()

# Platform billing rates — what Octech charges clients per call (same as outbound)
RATE_ANSWERED_USD   = 0.30   # per answered (connected) call
RATE_UNANSWERED_USD = 0.08   # per unanswered attempt


# ─────────────────────────────────────────────────────────────────────────────
# Pydantic request models
# ─────────────────────────────────────────────────────────────────────────────

class AgentSettingsPatch(BaseModel):
    """Fields that an org admin can update on the inbound agent."""
    name: str | None = None
    agent_name: str | None = None
    first_message: str | None = None
    system_prompt: str | None = None
    voice_speed: float | None = None
    max_call_duration: int | None = None
    recording_enabled: bool | None = None


class PhoneConfig(BaseModel):
    """Request body for enabling or disabling inbound on a phone number."""
    phone_number_id: str
    enable: bool


# ─────────────────────────────────────────────────────────────────────────────
# Helper — resolve which org to operate on
# ─────────────────────────────────────────────────────────────────────────────

async def _resolve_org_id(user: dict, org_id: str | None, db: AsyncSession) -> uuid.UUID:
    """
    Returns the target org UUID.
    - If org_id is supplied and caller is an Octech admin → use org_id
    - Otherwise → use the caller's own org
    Raises 403 if a non-admin tries to pass org_id.
    """
    if org_id:
        if user["org_role"] != "admin":
            raise HTTPException(status_code=403, detail="Only Octech admins can specify org_id")
        try:
            return uuid.UUID(org_id)
        except ValueError:
            raise HTTPException(status_code=400, detail="Invalid org_id")
    return uuid.UUID(user["org_id"])


async def _get_or_create_agent(org_id: uuid.UUID, db: AsyncSession) -> InboundAgent:
    """
    Returns the InboundAgent for the given org, creating a default one if none exists.
    This makes GET /inbound/agent safe to call at any time — it always returns something.
    """
    result = await db.execute(
        select(InboundAgent).where(InboundAgent.organisation_id == org_id)
    )
    agent = result.scalar_one_or_none()

    if not agent:
        # Auto-create a default agent so the UI always has something to render
        org_result = await db.execute(select(Organisation).where(Organisation.id == org_id))
        org = org_result.scalar_one_or_none()
        org_name = org.name if org else "Organisation"

        agent = InboundAgent(
            organisation_id=org_id,
            name=f"{org_name} Inbound Agent",
            settings={
                "agent_name": "Maya",
                "first_message": "Hello, thank you for calling. This is Maya. How can I help you today?",
                "system_prompt": (
                    "You are Maya, a professional and friendly AI receptionist. "
                    "Answer the caller's questions accurately. If you cannot help, "
                    "offer to have a relationship manager call them back."
                ),
                "voice_speed": 1.0,
                "max_call_duration": 600,
                "recording_enabled": False,
            },
        )
        db.add(agent)
        await db.commit()
        await db.refresh(agent)
        log.info("Auto-created InboundAgent for org_id=%s", org_id)

    return agent


# ─────────────────────────────────────────────────────────────────────────────
# GET /inbound/agent
# ─────────────────────────────────────────────────────────────────────────────

@router.get("/agent")
async def get_inbound_agent(
    org_id: str | None = Query(None),
    db: AsyncSession = Depends(get_db),
    user: dict = Depends(get_current_user),
):
    """
    Returns the inbound agent config for the org.
    Auto-creates a default agent if one does not yet exist.
    Octech admins can pass ?org_id= to view another org's agent.
    """
    target_org = await _resolve_org_id(user, org_id, db)
    agent = await _get_or_create_agent(target_org, db)

    return {
        "id": str(agent.id),
        "organisation_id": str(agent.organisation_id),
        "name": agent.name,
        "vapi_assistant_id": agent.vapi_assistant_id,
        "vapi_phone_number_id": agent.vapi_phone_number_id,
        "is_active": agent.is_active,
        "settings": agent.settings,
        "created_at": agent.created_at,
    }


# ─────────────────────────────────────────────────────────────────────────────
# PATCH /inbound/agent
# ─────────────────────────────────────────────────────────────────────────────

@router.patch("/agent")
async def update_inbound_agent(
    body: AgentSettingsPatch,
    org_id: str | None = Query(None),
    db: AsyncSession = Depends(get_db),
    user: dict = Depends(get_current_user),
):
    """
    Saves updated inbound agent settings.
    Org admins and Octech admins can call this.
    Analysts (user_role='analyst') are blocked — read-only access.
    """
    if user["user_role"] == "analyst":
        raise HTTPException(status_code=403, detail="Analysts cannot edit agent settings")

    target_org = await _resolve_org_id(user, org_id, db)
    agent = await _get_or_create_agent(target_org, db)

    # Update the agent display name if provided
    if body.name is not None:
        agent.name = body.name

    # Merge the settings fields — only overwrite keys that were actually sent
    new_settings = dict(agent.settings or {})
    for field in ("agent_name", "first_message", "system_prompt", "voice_speed",
                  "max_call_duration", "recording_enabled"):
        val = getattr(body, field, None)
        if val is not None:
            new_settings[field] = val
    agent.settings = new_settings

    await db.commit()
    log.info("InboundAgent settings updated org_id=%s", target_org)

    return {"ok": True, "settings": agent.settings}


# ─────────────────────────────────────────────────────────────────────────────
# POST /inbound/agent/push-to-vapi
# ─────────────────────────────────────────────────────────────────────────────

@router.post("/agent/push-to-vapi")
async def push_inbound_to_vapi(
    org_id: str | None = Query(None),
    db: AsyncSession = Depends(get_db),
    user: dict = Depends(get_current_user),
):
    """
    Creates or updates the Vapi assistant for the inbound agent.
    If no assistant exists yet, creates one and saves the returned ID.
    If one exists already, pushes the latest settings to update it.
    Octech admin only.
    """
    if user["org_role"] != "admin":
        raise HTTPException(status_code=403, detail="Only Octech admins can push to Vapi")

    target_org = await _resolve_org_id(user, org_id, db)
    agent = await _get_or_create_agent(target_org, db)

    try:
        if agent.vapi_assistant_id:
            result = await update_inbound_assistant(agent.vapi_assistant_id, agent.settings, agent.name)
            action = "updated"
        else:
            result = await create_inbound_assistant(agent.settings, agent.name)
            agent.vapi_assistant_id = result["id"]
            await db.commit()
            action = "created"
    except VapiError as exc:
        log.error("push_inbound_to_vapi failed org_id=%s: %s", target_org, exc)
        raise HTTPException(status_code=502, detail=f"Vapi error: {exc.body}")

    log.info("Inbound Vapi assistant %s id=%s org_id=%s", action, agent.vapi_assistant_id, target_org)
    return {"ok": True, "action": action, "vapi_assistant_id": agent.vapi_assistant_id}


# ─────────────────────────────────────────────────────────────────────────────
# GET /inbound/agent/phone-numbers
# ─────────────────────────────────────────────────────────────────────────────

@router.get("/agent/phone-numbers")
async def list_inbound_phone_numbers(
    user: dict = Depends(get_current_user),
):
    """
    Returns all Vapi phone numbers available to assign for inbound.
    Octech admin only — phone number management is a platform-level concern.
    """
    if user["org_role"] != "admin":
        raise HTTPException(status_code=403, detail="Only Octech admins can list phone numbers")

    try:
        async with httpx.AsyncClient() as client:
            r = await client.get(
                "https://api.vapi.ai/phone-number",
                headers={"Authorization": f"Bearer {settings.VAPI_API_KEY}"},
                timeout=15,
            )
        if r.status_code != 200:
            raise HTTPException(status_code=502, detail=f"Vapi returned {r.status_code}")
        numbers = r.json()
        return [
            {
                "id": n.get("id"),
                "number": n.get("number"),
                "name": n.get("name"),
                "provider": n.get("provider"),
            }
            for n in (numbers if isinstance(numbers, list) else numbers.get("results", []))
        ]
    except HTTPException:
        raise
    except Exception as exc:
        log.error("list_inbound_phone_numbers error: %s", exc, exc_info=True)
        raise HTTPException(status_code=502, detail="Could not fetch phone numbers from Vapi")


# ─────────────────────────────────────────────────────────────────────────────
# POST /inbound/agent/configure-phone
# ─────────────────────────────────────────────────────────────────────────────

@router.post("/agent/configure-phone")
async def configure_inbound_phone(
    body: PhoneConfig,
    org_id: str | None = Query(None),
    db: AsyncSession = Depends(get_db),
    user: dict = Depends(get_current_user),
):
    """
    Enables or disables inbound call routing on the given Vapi phone number.
    enable=True  → links the inbound assistant to the number
    enable=False → unlinks it (number stops routing to this assistant)
    Octech admin only.
    """
    if user["org_role"] != "admin":
        raise HTTPException(status_code=403, detail="Only Octech admins can configure phone numbers")

    target_org = await _resolve_org_id(user, org_id, db)
    agent = await _get_or_create_agent(target_org, db)

    if body.enable and not agent.vapi_assistant_id:
        raise HTTPException(
            status_code=400,
            detail="Push agent to Vapi first before enabling inbound on a phone number",
        )

    try:
        await configure_inbound_phone_number(
            phone_number_id=body.phone_number_id,
            assistant_id=agent.vapi_assistant_id if body.enable else None,
        )
    except VapiError as exc:
        log.error("configure_inbound_phone failed org_id=%s: %s", target_org, exc)
        raise HTTPException(status_code=502, detail=f"Vapi error: {exc.body}")

    # Persist the phone number linkage and active state
    agent.vapi_phone_number_id = body.phone_number_id if body.enable else None
    agent.is_active = body.enable
    await db.commit()

    log.info(
        "Inbound phone configured: org_id=%s phone=%s enable=%s",
        target_org, body.phone_number_id, body.enable,
    )
    return {"ok": True, "is_active": agent.is_active, "phone_number_id": agent.vapi_phone_number_id}


# ─────────────────────────────────────────────────────────────────────────────
# POST /inbound/agent/knowledge-base
# ─────────────────────────────────────────────────────────────────────────────

@router.post("/agent/knowledge-base")
async def upload_inbound_knowledge_base(
    file: UploadFile = File(...),
    org_id: str | None = Query(None),
    db: AsyncSession = Depends(get_db),
    user: dict = Depends(get_current_user),
):
    """
    Uploads a knowledge base file for the inbound agent.
    The file content is injected into the system prompt so the AI can reference it.
    Org admins and Octech admins can call this.
    """
    if user["user_role"] == "analyst":
        raise HTTPException(status_code=403, detail="Analysts cannot upload knowledge base files")

    target_org = await _resolve_org_id(user, org_id, db)
    agent = await _get_or_create_agent(target_org, db)

    content = await file.read()
    filename = file.filename or "knowledge_base.txt"

    try:
        vapi_file_id = await upload_file_to_vapi(content, filename)
    except VapiError as exc:
        log.error("upload_inbound_knowledge_base Vapi upload failed: %s", exc)
        raise HTTPException(status_code=502, detail=f"File upload to Vapi failed: {exc.body}")

    # Store the file content and Vapi file ID in the agent settings
    new_settings = dict(agent.settings or {})
    new_settings["knowledge_base_content"] = content.decode("utf-8", errors="replace")
    new_settings["knowledge_base_filename"] = filename
    new_settings["knowledge_base_file_id"] = vapi_file_id
    agent.settings = new_settings

    await db.commit()
    log.info("Inbound KB uploaded org_id=%s filename=%s vapi_file_id=%s", target_org, filename, vapi_file_id)

    return {
        "ok": True,
        "filename": filename,
        "size_bytes": len(content),
        "vapi_file_id": vapi_file_id,
    }


# ─────────────────────────────────────────────────────────────────────────────
# DELETE /inbound/agent/knowledge-base
# ─────────────────────────────────────────────────────────────────────────────

@router.delete("/agent/knowledge-base")
async def delete_inbound_knowledge_base(
    org_id: str | None = Query(None),
    db: AsyncSession = Depends(get_db),
    user: dict = Depends(get_current_user),
):
    """Removes the knowledge base file from the inbound agent settings."""
    if user["user_role"] == "analyst":
        raise HTTPException(status_code=403, detail="Analysts cannot remove knowledge base files")

    target_org = await _resolve_org_id(user, org_id, db)
    agent = await _get_or_create_agent(target_org, db)

    new_settings = dict(agent.settings or {})
    new_settings.pop("knowledge_base_content", None)
    new_settings.pop("knowledge_base_filename", None)
    new_settings.pop("knowledge_base_file_id", None)
    agent.settings = new_settings

    await db.commit()
    log.info("Inbound KB removed org_id=%s", target_org)
    return {"ok": True}


# ─────────────────────────────────────────────────────────────────────────────
# GET /inbound/analytics/summary
# ─────────────────────────────────────────────────────────────────────────────

@router.get("/analytics/summary")
async def inbound_summary(
    org_id: str | None = Query(None),
    db: AsyncSession = Depends(get_db),
    user: dict = Depends(get_current_user),
):
    """
    Returns aggregate statistics for all inbound calls for the org.
    Powers the four summary stat cards at the top of the Inbound Analytics tab.

    Returns:
      total_calls, answered count, answer_rate, avg_duration,
      resolution_rate, avg_csat, top_questions, sentiment_breakdown,
      total_cost, cost_per_call.
    """
    target_org = await _resolve_org_id(user, org_id, db)
    agent = await _get_or_create_agent(target_org, db)

    base = (
        Call.organisation_id == target_org,
        Call.direction == "inbound",
        Call.inbound_agent_id == agent.id,
    )

    # Total counts and cost
    totals = await db.execute(
        select(
            func.count().label("total"),
            func.sum(Call.cost_usd).label("total_cost"),
            func.avg(Call.duration_seconds).label("avg_duration"),
        ).where(*base)
    )
    t = totals.one()

    # Answered vs unanswered
    answered_result = await db.execute(
        select(func.count()).where(*base, Call.status == "answered")
    )
    answered = answered_result.scalar() or 0
    total = t.total or 0
    unanswered = total - answered
    total_cost = round(t.total_cost or 0, 2)

    # Platform billing: inbound is charged per connected call only.
    # There is no unanswered-attempt charge for inbound — the agent is always live,
    # so only calls that were actually answered generate a billing event.
    platform_cost = round(answered * RATE_ANSWERED_USD, 2)

    # Resolution rate — % of answered calls where issue_resolved = true
    resolved_result = await db.execute(
        select(func.count()).where(
            *base,
            Call.status == "answered",
            Call.analysis_data["issue_resolved"].astext == "true",
        )
    )
    resolved_count = resolved_result.scalar() or 0

    # Average CSAT from analysis_data
    csat_result = await db.execute(
        select(func.avg(cast(Call.analysis_data["csat_score"].astext, Float))).where(
            *base,
            Call.status == "answered",
            Call.analysis_data["csat_score"] != None,
        )
    )
    avg_csat_raw = csat_result.scalar()
    avg_csat = round(float(avg_csat_raw), 2) if avg_csat_raw is not None else None

    # Sentiment breakdown
    sentiment_result = await db.execute(
        select(Call.sentiment, func.count().label("cnt"))
        .where(*base, Call.status == "answered", Call.sentiment != None)
        .group_by(Call.sentiment)
    )
    sentiment = {row.sentiment: row.cnt for row in sentiment_result.all()}

    # Top questions — subquery pattern to avoid PostgreSQL GROUP BY parameterisation error
    q_sub = (
        select(Call.analysis_data["main_question_asked"].astext.label("question"))
        .where(
            *base,
            Call.status == "answered",
            Call.analysis_data["main_question_asked"] != None,
            Call.analysis_data["main_question_asked"].astext != "null",
            Call.analysis_data["main_question_asked"].astext != "",
        )
        .subquery()
    )
    q_result = await db.execute(
        select(q_sub.c.question, func.count().label("cnt"))
        .group_by(q_sub.c.question)
        .order_by(func.count().desc())
        .limit(10)
    )
    top_questions = [{"question": r.question, "count": r.cnt} for r in q_result.all()]

    return {
        "total_calls": total,
        "answered": answered,
        "unanswered": unanswered,
        "answer_rate": round(answered / total * 100, 1) if total else 0,
        "avg_duration_seconds": round(t.avg_duration or 0, 1),
        "resolution_rate": round(resolved_count / answered * 100, 1) if answered else 0,
        "resolved_count": resolved_count,
        "avg_csat": avg_csat,
        "total_cost": total_cost,
        "cost_per_call": round(total_cost / total, 4) if total else 0,
        # Platform billing: $0.30 per connected inbound call (no unanswered charge)
        "platform_cost": platform_cost,
        "platform_cost_per_answered": RATE_ANSWERED_USD,
        "top_questions": top_questions,
        "sentiment_breakdown": {
            "positive": sentiment.get("positive", 0),
            "neutral": sentiment.get("neutral", 0),
            "negative": sentiment.get("negative", 0),
        },
    }


# ─────────────────────────────────────────────────────────────────────────────
# GET /inbound/analytics/advanced
# ─────────────────────────────────────────────────────────────────────────────

@router.get("/analytics/advanced")
async def inbound_advanced(
    org_id: str | None = Query(None),
    db: AsyncSession = Depends(get_db),
    user: dict = Depends(get_current_user),
):
    """
    Returns 8 deep-dive analytics widgets for the inbound agent.

      1. volume_trend         — calls per day (last 90 days)
      2. call_intent          — distribution of why customers called
      3. resolution_rate_trend — daily resolution rate trend
      4. csat_distribution    — CSAT score histogram (1–5)
      5. escalation_rate      — % of answered calls escalated
      6. sentiment_trend      — sentiment counts per day (last 30 days)
      7. followup_workload    — open follow-ups by type
      8. outcome_breakdown    — call_outcome value counts

    All subquery patterns used on GROUP BY JSONB fields to avoid PostgreSQL
    parameterisation errors (same fix as in the outbound analytics router).
    """
    target_org = await _resolve_org_id(user, org_id, db)
    agent = await _get_or_create_agent(target_org, db)

    base = (
        Call.organisation_id == target_org,
        Call.direction == "inbound",
        Call.inbound_agent_id == agent.id,
    )
    answered_base = (*base, Call.status == "answered", Call.analysis_data != None)

    # Total answered count — reused in rate calculations below
    total_answered_result = await db.execute(select(func.count()).where(*answered_base))
    answered_count = total_answered_result.scalar() or 0

    # ── 1. Volume Trend — calls per day last 90 days ──────────────────────────
    volume_result = await db.execute(
        select(
            func.date(Call.called_at).label("day"),
            func.count().label("cnt"),
        )
        .where(*base, Call.called_at != None)
        .group_by(func.date(Call.called_at))
        .order_by(func.date(Call.called_at))
        .limit(90)
    )
    volume_trend = [{"day": str(r.day), "calls": r.cnt} for r in volume_result.all()]

    # ── 2. Call Intent Distribution — why are people calling ─────────────────
    intent_sub = (
        select(Call.analysis_data["call_intent"].astext.label("intent"))
        .where(*answered_base, Call.analysis_data["call_intent"] != None)
        .subquery()
    )
    intent_result = await db.execute(
        select(intent_sub.c.intent, func.count().label("cnt"))
        .group_by(intent_sub.c.intent)
        .order_by(func.count().desc())
    )
    call_intent = [{"intent": r.intent, "count": r.cnt} for r in intent_result.all()]

    # ── 3. Resolution Rate Trend — daily % resolved last 30 days ─────────────
    res_trend_result = await db.execute(
        select(
            func.date(Call.called_at).label("day"),
            func.count().label("total"),
            func.sum(
                func.cast(
                    Call.analysis_data["issue_resolved"].astext == "true",
                    Float,
                )
            ).label("resolved"),
        )
        .where(*answered_base, Call.called_at != None)
        .group_by(func.date(Call.called_at))
        .order_by(func.date(Call.called_at))
        .limit(30)
    )
    resolution_trend = [
        {
            "day": str(r.day),
            "resolution_pct": round((r.resolved or 0) / r.total * 100, 1) if r.total else 0,
            "calls": r.total,
        }
        for r in res_trend_result.all()
    ]

    # ── 4. CSAT Distribution (1–5) ────────────────────────────────────────────
    csat_sub = (
        select(Call.analysis_data["csat_score"].astext.label("score"))
        .where(*answered_base, Call.analysis_data["csat_score"] != None)
        .subquery()
    )
    csat_result = await db.execute(
        select(csat_sub.c.score, func.count().label("cnt"))
        .group_by(csat_sub.c.score)
        .order_by(csat_sub.c.score)
    )
    csat_rows = csat_result.all()
    csat_map = {r.score: r.cnt for r in csat_rows}
    csat_total = sum(csat_map.values())
    csat_sum = sum(int(s) * c for s, c in csat_map.items() if s and s.isdigit())
    csat_distribution = {
        "average": round(csat_sum / csat_total, 2) if csat_total else None,
        "total_responses": csat_total,
        "distribution": {str(i): csat_map.get(str(i), 0) for i in range(1, 6)},
    }

    # ── 5. Escalation Rate ────────────────────────────────────────────────────
    escalated_result = await db.execute(
        select(func.count()).where(
            *answered_base,
            Call.analysis_data["escalation_required"].astext == "true",
        )
    )
    escalated_count = escalated_result.scalar() or 0
    escalation_rate = {
        "escalated": escalated_count,
        "not_escalated": answered_count - escalated_count,
        "rate_pct": round(escalated_count / answered_count * 100, 1) if answered_count else 0,
    }

    # ── 6. Follow-up Workload ────────────────────────────────────────────────
    followup_total_result = await db.execute(
        select(func.count()).where(
            *answered_base,
            Call.analysis_data["follow_up_required"].astext == "true",
        )
    )
    followup_type_sub = (
        select(Call.analysis_data["follow_up_type"].astext.label("type"))
        .where(
            *answered_base,
            Call.analysis_data["follow_up_required"].astext == "true",
            Call.analysis_data["follow_up_type"] != None,
        )
        .subquery()
    )
    followup_type_result = await db.execute(
        select(followup_type_sub.c.type, func.count().label("cnt"))
        .group_by(followup_type_sub.c.type)
        .order_by(func.count().desc())
    )
    followup_workload = {
        "total": followup_total_result.scalar() or 0,
        "by_type": [{"type": r.type, "count": r.cnt} for r in followup_type_result.all()],
    }

    # ── 7. Outcome Breakdown — resolved/escalated/callback/transferred/unresolved
    outcome_sub = (
        select(Call.analysis_data["call_outcome"].astext.label("outcome"))
        .where(*answered_base, Call.analysis_data["call_outcome"] != None)
        .subquery()
    )
    outcome_result = await db.execute(
        select(outcome_sub.c.outcome, func.count().label("cnt"))
        .group_by(outcome_sub.c.outcome)
        .order_by(func.count().desc())
    )
    outcome_breakdown = [{"outcome": r.outcome, "count": r.cnt} for r in outcome_result.all()]

    # ── 8. Resolution Summary — total resolved vs unresolved ─────────────────
    resolved_result = await db.execute(
        select(func.count()).where(
            *answered_base,
            Call.analysis_data["issue_resolved"].astext == "true",
        )
    )
    resolved_count = resolved_result.scalar() or 0
    resolution_summary = {
        "resolved": resolved_count,
        "unresolved": answered_count - resolved_count,
        "rate_pct": round(resolved_count / answered_count * 100, 1) if answered_count else 0,
    }

    return {
        "volume_trend":       volume_trend,
        "call_intent":        call_intent,
        "resolution_trend":   resolution_trend,
        "csat_distribution":  csat_distribution,
        "escalation_rate":    escalation_rate,
        "followup_workload":  followup_workload,
        "outcome_breakdown":  outcome_breakdown,
        "resolution_summary": resolution_summary,
    }


# ─────────────────────────────────────────────────────────────────────────────
# GET /inbound/analytics/calls
# ─────────────────────────────────────────────────────────────────────────────

@router.get("/analytics/calls")
async def inbound_calls(
    page: int = Query(1, ge=1),
    per_page: int = Query(20, ge=1, le=100),
    outcome: str | None = Query(None),
    search: str | None = Query(None),
    org_id: str | None = Query(None),
    db: AsyncSession = Depends(get_db),
    user: dict = Depends(get_current_user),
):
    """
    Returns paginated inbound call records for the org's agent.
    Optionally filter by outcome (resolved/escalated etc.) or caller name/number search.
    Powers the Calls tab on the Inbound page.
    """
    target_org = await _resolve_org_id(user, org_id, db)
    agent = await _get_or_create_agent(target_org, db)

    query = select(Call).where(
        Call.organisation_id == target_org,
        Call.direction == "inbound",
        Call.inbound_agent_id == agent.id,
    )

    if outcome:
        query = query.where(Call.outcome == outcome)
    if search:
        query = query.where(
            Call.contact_name.ilike(f"%{search}%") |
            Call.phone_number.ilike(f"%{search}%")
        )

    query = query.order_by(Call.called_at.desc()).offset((page - 1) * per_page).limit(per_page)

    result = await db.execute(query)
    calls = result.scalars().all()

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
            "called_at": c.called_at,
            # Inbound-specific fields from analysis_data
            "call_intent": (c.analysis_data or {}).get("call_intent"),
            "issue_resolved": (c.analysis_data or {}).get("issue_resolved"),
        }
        for c in calls
    ]
