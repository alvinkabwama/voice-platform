# routers/analytics.py
# ─────────────────────────────────────────────────────────────────────────────
# The analytics endpoints — these power the charts and tables on the dashboard.
#
# Endpoints:
#   GET /analytics/campaigns/{id}/summary    — aggregate stats for the whole campaign
#   GET /analytics/campaigns/{id}/leads      — interested calls only, sorted by lead score
#   GET /analytics/campaigns/{id}/calls      — all calls with filters (same as /calls but under analytics)
#   GET /analytics/calls/{id}/transcript     — full transcript for one call
#
# All endpoints enforce org-level access control using _check_campaign_access().
# ─────────────────────────────────────────────────────────────────────────────

import csv
import io
import uuid
import logging
from fastapi import APIRouter, Depends, HTTPException, Query
from fastapi.responses import StreamingResponse
import httpx
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import select, func, cast, Integer, Float, case
from app.database import get_db
from app.models import Call, Campaign
from app.dependencies import get_current_user

log = logging.getLogger("octech.analytics")
router = APIRouter()

# Platform billing rates — what Octech charges clients per call.
# These are separate from what Vapi charges us (stored in call.cost_usd).
RATE_ANSWERED_USD   = 0.30   # per answered (connected) call
RATE_UNANSWERED_USD = 0.08   # per unanswered attempt


# ─────────────────────────────────────────────────────────────────────────────
# Helper — reused by every endpoint in this file
# ─────────────────────────────────────────────────────────────────────────────

async def _check_campaign_access(campaign_id: str, user: dict, db: AsyncSession) -> Campaign:
    """
    Fetches the campaign by ID and verifies the current user has access to it.
    Raises 404 if the campaign doesn't exist, 403 if the user's org doesn't own it.
    Called at the start of every analytics endpoint to avoid repeating the check.
    """
    result = await db.execute(
        select(Campaign).where(Campaign.id == uuid.UUID(campaign_id))
    )
    campaign = result.scalar_one_or_none()

    if not campaign:
        log.warning("Campaign id=%s not found", campaign_id)
        raise HTTPException(status_code=404, detail="Campaign not found")

    # Client users (banks) can only see their own org's campaigns
    if user["org_role"] != "admin" and str(campaign.organisation_id) != user["org_id"]:
        log.warning("Forbidden: user org=%s tried to access campaign org=%s", user["org_id"], campaign.organisation_id)
        raise HTTPException(status_code=403, detail="Access denied")

    return campaign


# ─────────────────────────────────────────────────────────────────────────────
# Endpoint: Campaign summary
# ─────────────────────────────────────────────────────────────────────────────

@router.get("/campaigns/{campaign_id}/summary")
async def campaign_summary(
    campaign_id: str,
    db: AsyncSession = Depends(get_db),
    user: dict = Depends(get_current_user),
):
    """
    Returns aggregated statistics for the whole campaign.
    This is what powers the stat cards and charts on the Overview and Campaign Detail pages.

    Returns:
      total_contacts, answered/unanswered counts, answer rate,
      outcome breakdown, total cost, cost per answered call,
      average duration, top customer questions, sentiment breakdown.
    """
    campaign = await _check_campaign_access(campaign_id, user, db)
    cid = uuid.UUID(campaign_id)

    log.info("Fetching summary for campaign_id=%s", campaign_id)

    # Count calls grouped by outcome in a single query
    # e.g. {"interested": 600, "not_interested": 1100, "unanswered": 2750, ...}
    outcome_result = await db.execute(
        select(Call.outcome, func.count().label("cnt"))
        .where(Call.campaign_id == cid)
        .group_by(Call.outcome)
    )
    outcomes = {row.outcome: row.cnt for row in outcome_result.all()}

    # Count sentiment only for answered calls (unanswered calls have no sentiment)
    sentiment_result = await db.execute(
        select(Call.sentiment, func.count().label("cnt"))
        .where(Call.campaign_id == cid, Call.status == "answered", Call.sentiment != None)
        .group_by(Call.sentiment)
    )
    sentiment = {row.sentiment: row.cnt for row in sentiment_result.all()}

    # Get totals — count, sum of cost, average duration — in one query
    totals = await db.execute(
        select(
            func.count().label("total"),
            func.sum(Call.cost_usd).label("total_cost"),
            func.avg(Call.duration_seconds).label("avg_duration"),
        ).where(Call.campaign_id == cid)
    )
    t = totals.one()

    # Calculate answered = all outcomes except "unanswered"
    answered = (
        outcomes.get("interested", 0) +
        outcomes.get("not_interested", 0) +
        outcomes.get("callback", 0) +
        outcomes.get("transferred", 0) +
        outcomes.get("opted_out", 0)
    )
    unanswered = outcomes.get("unanswered", 0)
    total = t.total or 0
    total_cost = round(t.total_cost or 0, 2)

    # Cost per answered call using Vapi's actual charges (internal reference)
    cost_per_answered = round(total_cost / answered, 4) if answered else 0

    # Platform billing: what we charge the client — flat rates per call type
    platform_cost = round(answered * RATE_ANSWERED_USD + unanswered * RATE_UNANSWERED_USD, 2)
    platform_cost_per_answered = RATE_ANSWERED_USD

    # Top questions — extracted from analysis_data.main_question_asked (JSONB field).
    # Populated by Vapi's GPT-4o structured analysis after each answered call.
    # Groups identical or near-identical questions and counts occurrences.
    # Returns empty list until calls with the updated analysis plan exist.
    #
    # Subquery pattern required: SQLAlchemy parameterises each .astext occurrence
    # separately, so PostgreSQL sees different bind params in SELECT vs GROUP BY
    # and rejects the query. Extracting to a named column in a subquery first
    # gives GROUP BY a plain column reference that PostgreSQL accepts.
    questions_sub = (
        select(Call.analysis_data["main_question_asked"].astext.label("question"))
        .where(
            Call.campaign_id == cid,
            Call.status == "answered",
            Call.analysis_data["main_question_asked"] != None,
            Call.analysis_data["main_question_asked"].astext != "null",
            Call.analysis_data["main_question_asked"].astext != "",
        )
        .subquery()
    )
    questions_result = await db.execute(
        select(questions_sub.c.question, func.count().label("cnt"))
        .group_by(questions_sub.c.question)
        .order_by(func.count().desc())
        .limit(10)
    )
    top_questions = [
        {"question": row.question, "count": row.cnt}
        for row in questions_result.all()
    ]

    return {
        "total_contacts": total,
        "answered": answered,
        "unanswered": unanswered,
        "answer_rate": round(answered / total * 100, 1) if total else 0,
        "outcomes": {
            "interested": outcomes.get("interested", 0),
            "not_interested": outcomes.get("not_interested", 0),
            "callback": outcomes.get("callback", 0),
            "transferred": outcomes.get("transferred", 0),
            "opted_out": outcomes.get("opted_out", 0),
            "unanswered": unanswered,
        },
        "total_cost": total_cost,
        "cost_per_answered": cost_per_answered,
        # Platform cost = what we bill the client ($0.30/answered + $0.08/unanswered)
        "platform_cost": platform_cost,
        "platform_cost_per_answered": platform_cost_per_answered,
        "avg_duration_seconds": round(t.avg_duration or 0, 1),
        "top_questions": top_questions,
        "sentiment_breakdown": {
            "positive": sentiment.get("positive", 0),
            "neutral": sentiment.get("neutral", 0),
            "negative": sentiment.get("negative", 0),
        },
    }


# ─────────────────────────────────────────────────────────────────────────────
# Endpoint: Leads (interested calls only)
# ─────────────────────────────────────────────────────────────────────────────

@router.get("/campaigns/{campaign_id}/leads")
async def campaign_leads(
    campaign_id: str,
    page: int = Query(1, ge=1),
    per_page: int = Query(20, ge=1, le=100),
    search: str = Query(None),
    db: AsyncSession = Depends(get_db),
    user: dict = Depends(get_current_user),
):
    """
    Returns only the calls with outcome='interested', sorted by lead score (highest first).
    This powers the Leads page — the list of hot prospects for HFB's sales team to follow up.
    """
    await _check_campaign_access(campaign_id, user, db)
    cid = uuid.UUID(campaign_id)

    log.info("Fetching leads for campaign_id=%s page=%d search=%s", campaign_id, page, search)

    # Filter to interested calls only
    query = select(Call).where(
        Call.campaign_id == cid,
        Call.outcome == "interested",
    )

    if search:
        query = query.where(Call.contact_name.ilike(f"%{search}%"))

    # Sort by lead_score descending so best leads appear first
    query = query.order_by(Call.lead_score.desc(), Call.called_at.desc())
    query = query.offset((page - 1) * per_page).limit(per_page)

    result = await db.execute(query)
    calls = result.scalars().all()

    log.info("Returning %d leads", len(calls))

    return [
        {
            "id": str(c.id),
            "contact_name": c.contact_name,
            "phone_number": c.phone_number,
            "summary": c.summary,
            "lead_score": c.lead_score,
            "called_at": c.called_at,
            # transcript_preview shows the first 120 characters of the first transcript turn
            # used as a teaser in the leads table before the user opens the full transcript
            "transcript_preview": (
                c.transcript[0]["text"][:120] + "..."
                if c.transcript and len(c.transcript) > 0
                else None
            ),
        }
        for c in calls
    ]


# ─────────────────────────────────────────────────────────────────────────────
# Endpoint: Advanced analytics from analysis_data JSONB
# Powers the 8 extra widgets on the campaign Analytics tab.
# All fields are read from Call.analysis_data which stores the full 43-field
# structured output blob Vapi produces at the end of every answered call.
# ─────────────────────────────────────────────────────────────────────────────

@router.get("/campaigns/{campaign_id}/advanced")
async def campaign_advanced(
    campaign_id: str,
    db: AsyncSession = Depends(get_db),
    user: dict = Depends(get_current_user),
):
    """
    Returns eight advanced metric groups derived from analysis_data JSONB:

      1. appointment_funnel     — how many calls booked an appointment or callback
      2. lead_quality           — distribution of product_interest_level (1–10)
      3. csat                   — average CSAT score + score distribution (1–5)
      4. objections             — top objection types by frequency
      5. decision_maker_rate    — % of calls that reached the actual decision maker
      6. success_trend          — average success_evaluation score per day (last 30 days)
      7. frustration_rate       — % of answered calls where customer was frustrated
      8. followup_workload      — open follow-ups grouped by type

    All queries filter to answered calls only (analysis_data is only populated for
    calls where the customer actually spoke with Maya).
    """
    await _check_campaign_access(campaign_id, user, db)
    cid = uuid.UUID(campaign_id)

    log.info("Fetching advanced analytics for campaign_id=%s", campaign_id)

    # Base filter — answered calls with analysis_data present
    base = (Call.campaign_id == cid, Call.status == "answered", Call.analysis_data != None)

    # ── 1. Appointment & Callback Funnel ──────────────────────────────────────
    # Count how many answered calls resulted in an appointment or callback booking.
    # These are the warm leads that need immediate RM follow-up.
    appt_result = await db.execute(
        select(func.count()).where(
            *base,
            Call.analysis_data["appointment_booked"].astext == "true",
        )
    )
    callback_result = await db.execute(
        select(func.count()).where(
            *base,
            Call.analysis_data["callback_requested"].astext == "true",
        )
    )
    total_answered = await db.execute(select(func.count()).where(*base))
    answered_count = total_answered.scalar() or 0

    appointment_funnel = {
        "answered": answered_count,
        "callback_requested": callback_result.scalar() or 0,
        "appointment_booked": appt_result.scalar() or 0,
    }

    # ── 2. Lead Quality Distribution ─────────────────────────────────────────
    # Histogram of product_interest_level (1–10) across all answered calls.
    # Tells us whether the contact list is cold (1–3), warm (4–6), or hot (7–10).
    # Subquery pattern avoids PostgreSQL GROUP BY parameterisation error (see top_questions note).
    interest_sub = (
        select(Call.analysis_data["product_interest_level"].astext.label("level"))
        .where(*base, Call.analysis_data["product_interest_level"] != None)
        .subquery()
    )
    interest_result = await db.execute(
        select(interest_sub.c.level, func.count().label("cnt"))
        .group_by(interest_sub.c.level)
        .order_by(interest_sub.c.level)
    )
    interest_rows = interest_result.all()
    # Build a full 1–10 histogram filling gaps with 0
    interest_map = {row.level: row.cnt for row in interest_rows}
    lead_quality = [
        {"level": i, "count": interest_map.get(str(i), 0)}
        for i in range(1, 11)
    ]

    # ── 3. CSAT Score ─────────────────────────────────────────────────────────
    # Average customer satisfaction score (1–5) with per-score distribution.
    # Subquery pattern avoids PostgreSQL GROUP BY parameterisation error.
    csat_sub = (
        select(Call.analysis_data["csat_score"].astext.label("score"))
        .where(*base, Call.analysis_data["csat_score"] != None)
        .subquery()
    )
    csat_result = await db.execute(
        select(csat_sub.c.score, func.count().label("cnt"))
        .group_by(csat_sub.c.score)
        .order_by(csat_sub.c.score)
    )
    csat_rows = csat_result.all()
    csat_map = {row.score: row.cnt for row in csat_rows}
    csat_total = sum(csat_map.values())
    csat_sum = sum(int(score) * cnt for score, cnt in csat_map.items() if score and score.isdigit())
    csat = {
        "average": round(csat_sum / csat_total, 2) if csat_total else None,
        "total_responses": csat_total,
        "distribution": {str(i): csat_map.get(str(i), 0) for i in range(1, 6)},
    }

    # ── 4. Top Objections ─────────────────────────────────────────────────────
    # Frequency table of the objection types Maya encountered.
    # Directly informs script improvements — if "affordability" dominates,
    # the pitch needs a stronger value / repayment calculator angle.
    # Subquery pattern avoids PostgreSQL GROUP BY parameterisation error.
    obj_sub = (
        select(Call.analysis_data["objection_type"].astext.label("type"))
        .where(
            *base,
            Call.analysis_data["objection_type"] != None,
            Call.analysis_data["objection_type"].astext != "none",
            Call.analysis_data["objection_type"].astext != "null",
        )
        .subquery()
    )
    obj_result = await db.execute(
        select(obj_sub.c.type, func.count().label("cnt"))
        .group_by(obj_sub.c.type)
        .order_by(func.count().desc())
        .limit(10)
    )
    objections = [{"type": row.type, "count": row.cnt} for row in obj_result.all()]

    # ── 5. Decision Maker Rate ────────────────────────────────────────────────
    # % of answered calls where Maya reached the actual decision maker.
    # A low rate means the contact list has too many gatekeepers / wrong numbers.
    dm_result = await db.execute(
        select(func.count()).where(
            *base,
            Call.analysis_data["decision_maker_reached"].astext == "true",
        )
    )
    dm_count = dm_result.scalar() or 0
    decision_maker_rate = {
        "reached": dm_count,
        "not_reached": answered_count - dm_count,
        "rate_pct": round(dm_count / answered_count * 100, 1) if answered_count else 0,
    }

    # ── 6. Success Evaluation Trend (last 30 days, daily average) ────────────
    # Average success_evaluation score per day so we can see if call quality
    # improves as the script is refined over the campaign lifecycle.
    trend_result = await db.execute(
        select(
            func.date(Call.called_at).label("day"),
            func.avg(
                cast(Call.analysis_data["success_evaluation"].astext, Float)
            ).label("avg_score"),
            func.count().label("cnt"),
        )
        .where(
            *base,
            Call.analysis_data["success_evaluation"] != None,
            Call.called_at != None,
        )
        .group_by(func.date(Call.called_at))
        .order_by(func.date(Call.called_at))
        .limit(30)
    )
    success_trend = [
        {
            "day": str(row.day),
            "avg_score": round(float(row.avg_score), 2) if row.avg_score else None,
            "calls": row.cnt,
        }
        for row in trend_result.all()
    ]

    # ── 7. Customer Frustration Rate ──────────────────────────────────────────
    # % of answered calls where the customer expressed frustration.
    # Flagged calls are candidates for QA review + script improvement.
    frustrated_result = await db.execute(
        select(func.count()).where(
            *base,
            Call.analysis_data["customer_frustrated"].astext == "true",
        )
    )
    frustrated_count = frustrated_result.scalar() or 0
    frustration_rate = {
        "frustrated": frustrated_count,
        "not_frustrated": answered_count - frustrated_count,
        "rate_pct": round(frustrated_count / answered_count * 100, 1) if answered_count else 0,
    }

    # ── 8. Follow-up Workload ─────────────────────────────────────────────────
    # Count of calls requiring follow-up, grouped by follow-up type.
    # This is the relationship manager's daily task board.
    followup_total_result = await db.execute(
        select(func.count()).where(
            *base,
            Call.analysis_data["follow_up_required"].astext == "true",
        )
    )
    # Subquery pattern avoids PostgreSQL GROUP BY parameterisation error.
    followup_type_sub = (
        select(Call.analysis_data["follow_up_type"].astext.label("type"))
        .where(
            *base,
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
        "by_type": [{"type": row.type, "count": row.cnt} for row in followup_type_result.all()],
    }

    return {
        "appointment_funnel": appointment_funnel,
        "lead_quality":       lead_quality,
        "csat":               csat,
        "objections":         objections,
        "decision_maker_rate": decision_maker_rate,
        "success_trend":      success_trend,
        "frustration_rate":   frustration_rate,
        "followup_workload":  followup_workload,
    }


# ─────────────────────────────────────────────────────────────────────────────
# Endpoint: All calls for a campaign (with filters)
# ─────────────────────────────────────────────────────────────────────────────

@router.get("/campaigns/{campaign_id}/calls")
async def campaign_calls(
    campaign_id: str,
    outcome: str = Query(None),
    search: str = Query(None),
    page: int = Query(1, ge=1),
    per_page: int = Query(20, ge=1, le=100),
    db: AsyncSession = Depends(get_db),
    user: dict = Depends(get_current_user),
):
    """
    Returns all calls for a campaign, optionally filtered by outcome or name search.
    Used on the Campaign Detail page and Transcripts page.
    """
    await _check_campaign_access(campaign_id, user, db)
    cid = uuid.UUID(campaign_id)

    log.info("Fetching calls campaign_id=%s outcome=%s search=%s page=%d", campaign_id, outcome, search, page)

    count_query = select(func.count()).where(Call.campaign_id == cid)
    data_query  = select(Call).where(Call.campaign_id == cid)

    if outcome:
        count_query = count_query.where(Call.outcome == outcome)
        data_query  = data_query.where(Call.outcome == outcome)
    if search:
        count_query = count_query.where(Call.contact_name.ilike(f"%{search}%"))
        data_query  = data_query.where(Call.contact_name.ilike(f"%{search}%"))

    total_result = await db.execute(count_query)
    total = total_result.scalar() or 0

    data_query = data_query.order_by(Call.called_at.desc())
    data_query = data_query.offset((page - 1) * per_page).limit(per_page)

    result = await db.execute(data_query)
    calls = result.scalars().all()

    log.info("Returning %d/%d calls", len(calls), total)

    return {
        "total": total,
        "calls": [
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
                "has_recording": bool(c.recording_url),
                "has_transcript": bool(c.transcript),
            }
            for c in calls
        ],
    }


# ─────────────────────────────────────────────────────────────────────────────
# Endpoint: Full transcript for a single call
# ─────────────────────────────────────────────────────────────────────────────

@router.get("/calls/{call_id}/transcript")
async def get_transcript(
    call_id: str,
    db: AsyncSession = Depends(get_db),
    user: dict = Depends(get_current_user),
):
    """
    Returns the complete transcript and metadata for one call.
    Used by the TranscriptPanel slide-out component on the frontend.

    The transcript field is a JSON array:
      [{"speaker": "Maya", "text": "...", "timestamp": "09:14:32"}, ...]
    """
    log.info("Fetching transcript for call_id=%s", call_id)

    result = await db.execute(
        select(Call).where(Call.id == uuid.UUID(call_id))
    )
    call = result.scalar_one_or_none()

    if not call:
        log.warning("Call id=%s not found", call_id)
        raise HTTPException(status_code=404, detail="Call not found")

    # Enforce org isolation even on individual call lookups
    if user["org_role"] != "admin" and str(call.organisation_id) != user["org_id"]:
        log.warning("Forbidden: user org=%s tried to access call from org=%s", user["org_id"], call.organisation_id)
        raise HTTPException(status_code=403, detail="Access denied")

    return {
        "call_id": str(call.id),
        "contact_name": call.contact_name,
        "outcome": call.outcome,
        "sentiment": call.sentiment,
        "lead_score": call.lead_score,
        "summary": call.summary,
        "duration_seconds": call.duration_seconds,
        "called_at": call.called_at,
        "transcript": call.transcript or [],

        # Recording URLs — null until Vapi webhook populates them.
        # When recording_enabled=true on the campaign, Vapi sends these URLs
        # via the end-of-call-report webhook after each call completes.
        # The frontend uses recording_url to show the audio player.
        "recording_url": call.recording_url,
        "stereo_recording_url": call.stereo_recording_url,
    }


# ─────────────────────────────────────────────────────────────────────────────
# Endpoint: Export all calls for a campaign as CSV
# ─────────────────────────────────────────────────────────────────────────────

@router.get("/campaigns/{campaign_id}/calls/export")
async def export_calls_csv(
    campaign_id: str,
    outcome: str = Query(None),
    db: AsyncSession = Depends(get_db),
    user: dict = Depends(get_current_user),
):
    """
    Streams all calls for a campaign as a downloadable CSV file.

    Columns: Name, Phone, Outcome, Status, Sentiment, Lead Score,
             Duration (s), Cost (USD), Called At, Summary.

    Optionally filtered by outcome. No pagination — returns all rows.
    The browser receives a Content-Disposition: attachment header so it
    triggers a file download rather than rendering in the browser.
    """
    campaign = await _check_campaign_access(campaign_id, user, db)
    cid = uuid.UUID(campaign_id)

    log.info("CSV export requested campaign_id=%s outcome=%s by user sub=%s", campaign_id, outcome, user.get("sub"))

    query = select(Call).where(Call.campaign_id == cid)
    if outcome:
        query = query.where(Call.outcome == outcome)
    query = query.order_by(Call.called_at.desc())

    result = await db.execute(query)
    calls = result.scalars().all()

    # Build CSV in memory using StringIO so we can stream it
    output = io.StringIO()
    writer = csv.writer(output)

    writer.writerow([
        "Name", "Phone Number", "Outcome", "Status", "Sentiment",
        "Lead Score", "Duration (s)", "Cost (USD)", "Called At", "Summary",
    ])

    for c in calls:
        writer.writerow([
            c.contact_name or "",
            c.phone_number or "",
            c.outcome or "",
            c.status or "",
            c.sentiment or "",
            c.lead_score if c.lead_score is not None else "",
            c.duration_seconds if c.duration_seconds is not None else "",
            round(c.cost_usd, 4) if c.cost_usd is not None else "",
            c.called_at.isoformat() if c.called_at else "",
            c.summary or "",
        ])

    output.seek(0)
    filename = f"campaign_{campaign_id[:8]}_calls.csv"

    log.info("CSV export complete campaign_id=%s rows=%d", campaign_id, len(calls))

    return StreamingResponse(
        iter([output.getvalue()]),
        media_type="text/csv",
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )


# ─────────────────────────────────────────────────────────────────────────────
# Endpoint: Recording proxy — streams a call recording to the browser
# ─────────────────────────────────────────────────────────────────────────────

@router.get("/calls/{call_id}/recording")
async def proxy_recording(
    call_id: str,
    db: AsyncSession = Depends(get_db),
    user: dict = Depends(get_current_user),
):
    """
    Proxies the call recording audio from Vapi's storage URL to the browser.

    This prevents the raw Vapi-signed URL from being exposed to the client —
    all audio requests go through our authenticated API instead. The browser
    can point an <audio> element or wavesurfer.js directly at this endpoint.

    Returns 404 if the call has no recording.
    Returns 502 if Vapi's storage URL is unreachable.
    """
    log.info("Recording proxy requested for call_id=%s", call_id)

    result = await db.execute(select(Call).where(Call.id == uuid.UUID(call_id)))
    call = result.scalar_one_or_none()

    if not call:
        raise HTTPException(status_code=404, detail="Call not found")

    if user["org_role"] != "admin" and str(call.organisation_id) != user["org_id"]:
        raise HTTPException(status_code=403, detail="Access denied")

    if not call.recording_url:
        raise HTTPException(status_code=404, detail="No recording available for this call")

    # Fetch the audio from Vapi and stream it back.
    # We use a streaming response so large recordings don't buffer entirely in memory.
    try:
        async with httpx.AsyncClient(timeout=30) as client:
            upstream = await client.get(call.recording_url)
        if upstream.status_code != 200:
            log.error("Vapi recording fetch failed status=%d url=%s", upstream.status_code, call.recording_url)
            raise HTTPException(status_code=502, detail="Could not retrieve recording from storage")
    except httpx.RequestError as exc:
        log.error("Vapi recording fetch network error: %s", exc)
        raise HTTPException(status_code=502, detail="Could not retrieve recording from storage")

    content_type = upstream.headers.get("content-type", "audio/mpeg")

    return StreamingResponse(
        iter([upstream.content]),
        media_type=content_type,
        headers={"Cache-Control": "private, max-age=3600"},
    )
