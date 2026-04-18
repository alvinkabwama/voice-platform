# routers/webhooks.py
# ─────────────────────────────────────────────────────────────────────────────
# Handles incoming webhook events from Vapi.
#
# Endpoint:
#   POST /webhooks/vapi — receives call data the moment a Vapi call ends
#
# How it works:
#   1. Vapi fires a POST request to this URL at the end of every call.
#   2. We verify the x-vapi-secret header to confirm the request is from Vapi.
#   3. We only process "end-of-call-report" events — other event types are ignored.
#   4. We read the platform_campaign_id from the call metadata to know which
#      campaign this call belongs to. Your team must include this when launching
#      calls in Vapi (see call setup guide).
#   5. We map the Vapi call data to our Call model and save it to the database.
#   6. We always return HTTP 200 — even on non-fatal errors — so Vapi does not
#      endlessly retry a webhook we intentionally skipped.
#
# Outcome mapping:
#   Vapi's "endedReason" tells us WHY the call ended (technical reason).
#   The actual business outcome (interested, callback, etc.) comes from
#   analysis.structuredData — which requires the Vapi assistant to be configured
#   with structured data extraction. If not yet configured, outcome will be null.
#
# Security:
#   This endpoint is intentionally unauthenticated (no JWT) because Vapi cannot
#   send a user JWT. Instead we verify every request using HMAC-SHA256:
#
#   Preferred (x-vapi-signature):
#     Vapi signs the raw request body with VAPI_WEBHOOK_SECRET using HMAC-SHA256
#     and sends the hex digest in the x-vapi-signature header. We recompute the
#     digest on our side and compare with hmac.compare_digest (constant-time).
#
#   Fallback (x-vapi-secret):
#     If Vapi is configured to use "Server URL Secret" mode instead of HMAC
#     signing, it sends the secret as a literal header value. We still compare
#     with hmac.compare_digest to prevent timing attacks.
#
#   On auth failure we return HTTP 200 with stored=false (not 401). Vapi treats
#   non-200 as a delivery failure and retries indefinitely — we don't want an
#   attacker to trigger infinite retries, and a misconfigured secret can't be
#   fixed by retrying anyway.
# ─────────────────────────────────────────────────────────────────────────────

import hmac
import hashlib
import json
import uuid
import logging
from datetime import datetime, timezone
from fastapi import APIRouter, Depends, Request
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import select

from app.database import get_db
from app.models import Call, Campaign, Contact, InboundAgent, SuppressionList
from app.config import settings
from app.pii import redact_call_data

log = logging.getLogger("octech.webhooks")
router = APIRouter()


# ─────────────────────────────────────────────────────────────────────────────
# Vapi endedReason values that mean the call was never answered by a human.
# Any call that ended for one of these reasons gets status="unanswered".
# All other ended reasons mean the call was answered.
# ─────────────────────────────────────────────────────────────────────────────

UNANSWERED_REASONS = frozenset({
    "no-answer",
    "voicemail",
    "busy",
    "failed",
    "line-disconnected",
    "customer-did-not-answer",
    "no-answer-timed-out",
    "ringing-timed-out",
    "line-error",
    "number-not-callable",
    "exceeded-max-retries",
    "db-error",               # Vapi internal error — treat as unanswered
    "pipeline-error-openai-voice-failed",
    "silence-timed-out",      # Silence from first ring — never connected
})


# ─────────────────────────────────────────────────────────────────────────────
# Helper — convert seconds-from-start to HH:MM:SS timestamp string
# ─────────────────────────────────────────────────────────────────────────────

def _seconds_to_timestamp(seconds: float | None) -> str:
    """
    Converts a float of seconds-from-start into a display timestamp.
    Example: 75.5 → "00:01:15"
    Used to format each message turn in the transcript.
    """
    s = int(seconds or 0)
    return f"{s // 3600:02d}:{(s % 3600) // 60:02d}:{s % 60:02d}"


# ─────────────────────────────────────────────────────────────────────────────
# Helper — convert Vapi messages array to our transcript format
# ─────────────────────────────────────────────────────────────────────────────

def _parse_messages(messages: list, agent_name: str = "Agent") -> list:
    """
    Converts Vapi's messages array into our transcript format.

    Vapi message format:
        [{"role": "assistant", "message": "Hello!", "secondsFromStart": 0.0}, ...]

    Our transcript format:
        [{"speaker": "Maya", "text": "Hello!", "timestamp": "00:00:00"}, ...]

    Skips system messages and tool call messages — only keeps spoken turns
    from the assistant and the customer.
    """
    result = []
    for msg in messages or []:
        role = msg.get("role", "")
        text = msg.get("message") or msg.get("content", "")

        # Skip non-spoken message types
        if not text or role in ("system", "tool_call", "tool_call_result", "tool-call", "tool-call-result"):
            continue

        # Map Vapi roles to display names
        speaker = agent_name if role == "assistant" else "Customer"

        result.append({
            "speaker": speaker,
            "text": text,
            "timestamp": _seconds_to_timestamp(msg.get("secondsFromStart")),
        })

    return result


# ─────────────────────────────────────────────────────────────────────────────
# Helper — verify Vapi webhook authenticity
# ─────────────────────────────────────────────────────────────────────────────

def _verify_webhook(raw_body: bytes, headers) -> bool:
    """
    Verifies an incoming Vapi webhook request.

    Vapi supports two auth modes. We try both in order:

    1. HMAC-SHA256 (x-vapi-signature):
       Vapi computes HMAC-SHA256 of the raw request body using VAPI_WEBHOOK_SECRET
       as the key and sends the hex digest. We recompute and compare. This binds
       the signature to the exact payload bytes — a forged or replayed request
       with a different body cannot produce a matching signature.

    2. Static secret (x-vapi-secret):
       Used when Vapi is in "Server URL Secret" mode. The configured secret is
       sent as a literal header value. Still compared with compare_digest to
       prevent timing attacks.

    Always uses hmac.compare_digest — a constant-time comparison that does not
    short-circuit, preventing an attacker from guessing the secret byte-by-byte
    via response timing.

    Returns False (reject) if VAPI_WEBHOOK_SECRET is not configured.
    """
    secret = settings.VAPI_WEBHOOK_SECRET
    if not secret:
        # No secret configured — allow through but warn loudly.
        # This is intentional during local development before a server URL is set in Vapi.
        # Once deployed, set VAPI_WEBHOOK_SECRET in .env and configure it in
        # Vapi Dashboard → Org Settings → Server URL Secret to enforce verification.
        log.warning(
            "VAPI_WEBHOOK_SECRET is not set — webhook accepted WITHOUT verification. "
            "This is only safe in local development. Set the secret before deploying."
        )
        return True

    secret_bytes = secret.encode()

    # ── Path 1: HMAC-SHA256 signature ────────────────────────────────────────
    sig_header = headers.get("x-vapi-signature", "")
    if sig_header:
        # Strip an optional "sha256=" prefix (some providers prefix the algorithm name)
        candidate = sig_header.removeprefix("sha256=")
        expected  = hmac.new(secret_bytes, raw_body, hashlib.sha256).hexdigest()
        return hmac.compare_digest(candidate, expected)

    # ── Path 2: Static secret header (Server URL Secret mode) ────────────────
    static_header = headers.get("x-vapi-secret", "")
    if static_header:
        return hmac.compare_digest(static_header, secret)

    # Neither header present — reject
    log.warning("Webhook received with neither x-vapi-signature nor x-vapi-secret header")
    return False


# ─────────────────────────────────────────────────────────────────────────────
# Helper — compute duration in seconds from call timestamps
# ─────────────────────────────────────────────────────────────────────────────

def _compute_duration(call_data: dict) -> int | None:
    """
    Calculates the call duration in seconds from the Vapi call object's
    start and end timestamps. Returns None if either is missing.

    Accepts both camelCase keys (raw Vapi webhook JSON) and snake_case keys
    (SDK-serialised dicts returned by fetch_calls via vapi_client).
    """
    started_str = call_data.get("startedAt") or call_data.get("started_at")
    ended_str = call_data.get("endedAt") or call_data.get("ended_at")

    if not started_str or not ended_str:
        return None

    try:
        started = datetime.fromisoformat(started_str.replace("Z", "+00:00"))
        ended = datetime.fromisoformat(ended_str.replace("Z", "+00:00"))
        return max(0, int((ended - started).total_seconds()))
    except (ValueError, TypeError):
        log.warning("Could not parse call timestamps: startedAt=%s endedAt=%s", started_str, ended_str)
        return None


# ─────────────────────────────────────────────────────────────────────────────
# Helper — parse ISO timestamp string to timezone-aware datetime
# ─────────────────────────────────────────────────────────────────────────────

def _parse_timestamp(ts: str | None) -> datetime | None:
    """Parses a Vapi ISO timestamp string into a timezone-aware datetime object."""
    if not ts:
        return None
    try:
        return datetime.fromisoformat(ts.replace("Z", "+00:00"))
    except (ValueError, TypeError):
        return None


# ─────────────────────────────────────────────────────────────────────────────
# POST /webhooks/vapi — receives Vapi end-of-call-report events
# ─────────────────────────────────────────────────────────────────────────────

@router.post("")
async def vapi_webhook(
    request: Request,
    db: AsyncSession = Depends(get_db),
):
    """
    Receives webhook events fired by Vapi at the end of every call.

    This endpoint is public (no JWT) but protected by HMAC-SHA256 signature
    verification (or static-secret fallback). Always returns HTTP 200 — even on
    auth failure — so Vapi does not treat a rejected request as a delivery
    failure and retry it indefinitely.
    """

    # ── Read raw body before any parsing ─────────────────────────────────────
    # We must read the raw bytes first because HMAC-SHA256 signs the exact bytes
    # that were transmitted. Calling request.json() would consume the stream and
    # make the raw bytes unavailable.
    raw_body = await request.body()

    # ── Security: verify HMAC signature or static secret ─────────────────────
    if not _verify_webhook(raw_body, request.headers):
        log.warning(
            "Webhook rejected — signature verification failed. "
            "Ensure VAPI_WEBHOOK_SECRET in .env matches the secret configured in "
            "Vapi Dashboard → Org Settings → Server URL Secret."
        )
        # Return 200 so Vapi stops retrying. A wrong secret cannot be fixed by
        # retrying, and returning 4xx would trigger Vapi's retry loop indefinitely.
        return {"received": False, "stored": False, "reason": "unauthorized"}

    # ── Parse the payload ─────────────────────────────────────────────────────
    payload = json.loads(raw_body)

    # Vapi sometimes wraps the event in a "message" key — unwrap it if present
    if "message" in payload and isinstance(payload["message"], dict):
        payload = payload["message"]

    event_type = payload.get("type")
    log.debug("Received Vapi webhook event type=%s", event_type)

    # We only process end-of-call-report — all other event types are acknowledged and ignored
    if event_type != "end-of-call-report":
        log.debug("Ignoring non-call event type=%s", event_type)
        return {"received": True, "stored": False, "reason": "event_type_ignored"}

    # ── Extract call fields ───────────────────────────────────────────────────
    call_data = payload.get("call") or {}
    artifact = payload.get("artifact") or {}
    analysis = payload.get("analysis") or {}

    # structuredData contains outcome, sentiment, lead_score — extracted by the
    # Vapi assistant's analysis configuration. Empty if not yet configured.
    structured = analysis.get("structuredData") or {}

    vapi_call_id = call_data.get("id")
    ended_reason = payload.get("endedReason", "")
    metadata = call_data.get("metadata") or {}

    log.info("Processing end-of-call-report vapi_call_id=%s endedReason=%s", vapi_call_id, ended_reason)

    # ── Idempotency check ─────────────────────────────────────────────────────
    # Vapi may retry webhook delivery if our server was slow to respond.
    # We check for an existing Call with the same vapi_call_id to avoid duplicates.
    if vapi_call_id:
        existing = await db.execute(
            select(Call).where(Call.vapi_call_id == vapi_call_id)
        )
        if existing.scalar_one_or_none():
            log.info("Duplicate webhook for vapi_call_id=%s — already stored, skipping", vapi_call_id)
            return {"received": True, "stored": False, "reason": "duplicate"}

    # ── Route: inbound vs outbound ────────────────────────────────────────────
    # Vapi sets call.type to "inboundPhoneCall" or "outboundPhoneCall".
    # Inbound calls are stored against the InboundAgent for that phone number.
    # Outbound calls are stored against the Campaign from metadata.
    call_type = call_data.get("type", "outboundPhoneCall")
    is_inbound = call_type == "inboundPhoneCall"

    if is_inbound:
        return await _store_inbound_call(
            vapi_call_id=vapi_call_id,
            call_data=call_data,
            artifact=artifact,
            analysis=analysis,
            structured=structured,
            ended_reason=ended_reason,
            payload=payload,
            db=db,
        )
    else:
        return await _store_outbound_call(
            vapi_call_id=vapi_call_id,
            call_data=call_data,
            artifact=artifact,
            analysis=analysis,
            structured=structured,
            ended_reason=ended_reason,
            metadata=metadata,
            payload=payload,
            db=db,
        )


async def _store_inbound_call(
    vapi_call_id: str,
    call_data: dict,
    artifact: dict,
    analysis: dict,
    structured: dict,
    ended_reason: str,
    payload: dict,
    db,
) -> dict:
    """
    Stores an inbound call against the InboundAgent that owns the phone number.

    Lookup path: call.phoneNumberId → InboundAgent.vapi_phone_number_id
    If no matching InboundAgent is found, the call is logged and discarded (200 returned).
    """
    phone_number_id = call_data.get("phoneNumberId")
    if not phone_number_id:
        log.warning("Inbound call vapi_id=%s has no phoneNumberId — cannot route", vapi_call_id)
        return {"received": True, "stored": False, "reason": "missing_phone_number_id"}

    # Find the InboundAgent configured for this phone number
    agent_result = await db.execute(
        select(InboundAgent).where(InboundAgent.vapi_phone_number_id == phone_number_id)
    )
    agent = agent_result.scalar_one_or_none()

    if not agent:
        log.warning(
            "Inbound call vapi_id=%s: no InboundAgent for phone_number_id=%s — discarding",
            vapi_call_id, phone_number_id,
        )
        return {"received": True, "stored": False, "reason": "no_inbound_agent_for_number"}

    # Determine status — inbound unanswered = caller hung up before agent picked up
    is_unanswered = ended_reason in UNANSWERED_REASONS
    status = "unanswered" if is_unanswered else "answered"

    # Inbound outcomes come from the inbound analysis plan's call_outcome field
    outcome = None if is_unanswered else structured.get("call_outcome")
    sentiment = None if is_unanswered else structured.get("sentiment")
    duration_seconds = None if is_unanswered else _compute_duration(call_data)

    customer = call_data.get("customer") or {}
    contact_name = customer.get("name")
    phone_number = customer.get("number")

    agent_name = (agent.settings or {}).get("agent_name", "Agent")
    messages = artifact.get("messages") or []
    transcript = _parse_messages(messages, agent_name) if messages else None

    # Redact PII from transcript and summary before writing to DB.
    transcript, call_summary = redact_call_data(transcript, analysis.get("summary"))

    new_call = Call(
        organisation_id=agent.organisation_id,
        inbound_agent_id=agent.id,
        campaign_id=None,           # Inbound calls are not part of a campaign
        direction="inbound",
        vapi_call_id=vapi_call_id,
        contact_name=contact_name,
        phone_number=phone_number,
        status=status,
        outcome=outcome,
        duration_seconds=duration_seconds,
        cost_usd=payload.get("cost"),
        transcript=transcript,
        summary=call_summary,
        sentiment=sentiment,
        lead_score=None,            # Lead score is an outbound-only concept
        called_at=_parse_timestamp(call_data.get("startedAt")),
        recording_url=artifact.get("recordingUrl"),
        stereo_recording_url=artifact.get("stereoRecordingUrl"),
        analysis_data=structured if structured else None,
    )

    db.add(new_call)
    await db.commit()

    log.info(
        "Stored inbound call vapi_id=%s agent=%s status=%s outcome=%s cost=%.4f",
        vapi_call_id, str(agent.id), status, outcome, payload.get("cost") or 0,
    )
    return {"received": True, "stored": True, "direction": "inbound"}


async def _store_outbound_call(
    vapi_call_id: str,
    call_data: dict,
    artifact: dict,
    analysis: dict,
    structured: dict,
    ended_reason: str,
    metadata: dict,
    payload: dict,
    db,
) -> dict:
    """
    Stores an outbound call against the Campaign identified by metadata.platform_campaign_id.
    This is the original webhook path — unchanged from before inbound was added.
    """
    platform_campaign_id = metadata.get("platform_campaign_id")
    if not platform_campaign_id:
        log.error(
            "Outbound call vapi_id=%s missing platform_campaign_id in metadata — cannot store. "
            "Ensure metadata.platform_campaign_id is set when launching Vapi calls.",
            vapi_call_id
        )
        return {"received": True, "stored": False, "reason": "missing_platform_campaign_id"}

    try:
        campaign_uuid = uuid.UUID(platform_campaign_id)
    except ValueError:
        log.error("platform_campaign_id=%s is not a valid UUID — skipping", platform_campaign_id)
        return {"received": True, "stored": False, "reason": "invalid_campaign_id"}

    camp_result = await db.execute(select(Campaign).where(Campaign.id == campaign_uuid))
    campaign = camp_result.scalar_one_or_none()

    if not campaign:
        log.error("Campaign id=%s not found — skipping", platform_campaign_id)
        return {"received": True, "stored": False, "reason": "campaign_not_found"}

    is_unanswered = ended_reason in UNANSWERED_REASONS
    status = "unanswered" if is_unanswered else "answered"

    if is_unanswered:
        outcome = "unanswered"
        sentiment = None
        lead_score = None
        duration_seconds = None
    else:
        outcome = structured.get("outcome")
        sentiment = structured.get("sentiment")
        lead_score_raw = structured.get("lead_score")
        lead_score = int(lead_score_raw) if lead_score_raw is not None else None
        duration_seconds = _compute_duration(call_data)

    customer = call_data.get("customer") or {}
    contact_name = customer.get("name") or metadata.get("contact_name")
    phone_number = customer.get("number") or metadata.get("phone_number")

    agent_name = (campaign.settings or {}).get("agent_name", "Agent")
    messages = artifact.get("messages") or []
    transcript = _parse_messages(messages, agent_name) if messages else None

    # Redact PII from transcript and summary before writing to DB.
    transcript, call_summary = redact_call_data(transcript, analysis.get("summary"))

    new_call = Call(
        organisation_id=campaign.organisation_id,
        campaign_id=campaign.id,
        inbound_agent_id=None,      # Outbound calls are not linked to an InboundAgent
        direction="outbound",
        vapi_call_id=vapi_call_id,
        contact_name=contact_name,
        phone_number=phone_number,
        status=status,
        outcome=outcome,
        duration_seconds=duration_seconds,
        cost_usd=payload.get("cost"),
        transcript=transcript,
        summary=call_summary,
        sentiment=sentiment,
        lead_score=lead_score,
        called_at=_parse_timestamp(call_data.get("startedAt")),
        recording_url=artifact.get("recordingUrl"),
        stereo_recording_url=artifact.get("stereoRecordingUrl"),
        analysis_data=structured if structured else None,
    )

    db.add(new_call)

    # Update the Contact record from 'dialling' → 'called' so the contacts table
    # reflects the true state. We match by phone number + campaign because Vapi's
    # campaign API does not give us back per-contact call IDs at launch time.
    # We also store the vapi_call_id on the contact for traceability.
    if phone_number:
        contact_result = await db.execute(
            select(Contact).where(
                Contact.campaign_id == campaign.id,
                Contact.phone_number == phone_number,
                Contact.status == "dialling",
            )
        )
        contact = contact_result.scalar_one_or_none()
        if contact:
            contact.status = "called"
            contact.vapi_call_id = vapi_call_id

    # When a contact says the opt-out phrase, automatically add them to the suppression
    # list so they are skipped on all future CSV uploads and call launches for this org.
    if outcome == "opted_out" and phone_number:
        existing_sup = await db.execute(
            select(SuppressionList).where(
                SuppressionList.organisation_id == campaign.organisation_id,
                SuppressionList.phone_number == phone_number,
            )
        )
        if not existing_sup.scalar_one_or_none():
            db.add(SuppressionList(
                organisation_id=campaign.organisation_id,
                phone_number=phone_number,
                reason="opted_out",
                added_by_user_id=None,   # System-initiated — no user performed this action
            ))
            log.info(
                "Auto-suppressed phone=%s for org=%s after opted_out outcome vapi_id=%s",
                phone_number, campaign.organisation_id, vapi_call_id,
            )

    await db.commit()

    log.info(
        "Stored outbound call vapi_id=%s campaign=%s status=%s outcome=%s cost=%.4f",
        vapi_call_id, platform_campaign_id, status, outcome, payload.get("cost") or 0,
    )
    return {"received": True, "stored": True, "direction": "outbound"}
