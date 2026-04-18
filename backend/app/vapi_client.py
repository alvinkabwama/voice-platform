# app/vapi_client.py
# ─────────────────────────────────────────────────────────────────────────────
# Thin async client for the Vapi API, built on the official vapi-server-sdk.
#
# All communication with Vapi goes through this module — nowhere else in the
# codebase calls Vapi directly. If Vapi's API changes, there is exactly one
# file to update.
#
# Three operations are supported:
#   create_assistant(settings, name) → creates a new Vapi assistant, returns Assistant
#   update_assistant(id, settings, name) → updates an existing Vapi assistant
#   fetch_calls(assistant_id) → returns all call records for an assistant
#
# Authentication:
#   AsyncVapi is initialised with settings.VAPI_API_KEY. The SDK handles all
#   Authorization headers automatically.
#
# Error handling:
#   All methods raise VapiError on non-2xx responses. The SDK raises ApiError
#   internally; we catch it and re-raise as VapiError so callers throughout
#   the codebase depend on exactly one exception type.
# ─────────────────────────────────────────────────────────────────────────────

from __future__ import annotations

import logging
from datetime import datetime, timezone

from vapi import AsyncVapi
from vapi.core.api_error import ApiError

# Typed SDK objects used when building the assistant payload
from vapi.types.create_assistant_dto_model import CreateAssistantDtoModel_Openai
from vapi.types.create_assistant_dto_voice import CreateAssistantDtoVoice_11Labs
from vapi.types.create_assistant_dto_transcriber import CreateAssistantDtoTranscriber_Deepgram
from vapi.types.open_ai_message import OpenAiMessage
from vapi.types.analysis_plan import AnalysisPlan
from vapi.types.structured_data_plan import StructuredDataPlan
from vapi.types.json_schema import JsonSchema
from vapi.types.artifact_plan import ArtifactPlan
from vapi.types.vapi_voicemail_detection_plan import VapiVoicemailDetectionPlan
from vapi.types.create_customer_dto import CreateCustomerDto
from vapi.types.assistant_overrides import AssistantOverrides
from vapi.types.schedule_plan import SchedulePlan

# UpdateAssistantDto uses types from the assistants sub-package
from vapi.assistants.types.update_assistant_dto_model import UpdateAssistantDtoModel_Openai
from vapi.assistants.types.update_assistant_dto_voice import UpdateAssistantDtoVoice_11Labs
from vapi.assistants.types.update_assistant_dto_transcriber import UpdateAssistantDtoTranscriber_Deepgram

import httpx

from app.config import settings

log = logging.getLogger("octech.vapi_client")

# Maximum calls to retrieve per SDK list call — Vapi's API maximum is 1000
CALLS_PAGE_LIMIT = 1000


class VapiError(Exception):
    """
    Raised when any Vapi API call fails.

    Wraps the SDK's ApiError so callers catch a single named exception type
    rather than the internal SDK error, keeping callers decoupled from the SDK.
    """

    def __init__(self, status: int | None, body: object):
        self.status = status
        self.body = body
        super().__init__(f"Vapi API error {status}: {body}")


def _make_client() -> AsyncVapi:
    """Returns a configured AsyncVapi client using the API key from settings."""
    return AsyncVapi(token=settings.VAPI_API_KEY)


def _build_openai_model(system_prompt: str) -> CreateAssistantDtoModel_Openai:
    """
    Builds the OpenAI GPT-4o model config for assistant creation.
    Temperature 0.7 gives consistent, professional responses without being robotic.
    """
    return CreateAssistantDtoModel_Openai(
        provider="openai",
        model="gpt-4o",
        messages=[
            # The system message drives the assistant's entire personality and rules
            OpenAiMessage(role="system", content=system_prompt),
        ],
        temperature=0.7,
    )


def _build_elevenlabs_voice(voice_speed: float) -> CreateAssistantDtoVoice_11Labs:
    """
    Builds the ElevenLabs voice config for assistant creation.
    Sarah (EXAVITQu4vr4xnSDxMaL) is a clear, professional voice suitable for
    the East African market.
    """
    return CreateAssistantDtoVoice_11Labs(
        provider="11labs",
        voice_id="EXAVITQu4vr4xnSDxMaL",  # Sarah — ElevenLabs voice ID
        speed=voice_speed,
    )


def _build_analysis_plan() -> AnalysisPlan:
    """
    Instructs Vapi to extract the full set of structured analytics from every
    call transcript. We request everything — more data is always better, and
    any field not applicable to a specific call will simply be null.

    Fields are grouped by category matching Vapi's template library:
      Core         — outcome, sentiment, lead_score (always required)
      Summary      — call_summary, success metrics
      Appointment  — booking tracking fields
      Feedback     — CSAT, NPS, customer effort
      Sales        — lead qualification, revenue, products discussed
      Support      — issue resolution, escalation, troubleshooting
      QA           — script adherence, compliance, quality scoring

    The full blob is stored in Call.analysis_data (JSONB). The most important
    fields (outcome, sentiment, lead_score) are also promoted to their own
    indexed columns for fast querying and filtering.
    """
    schema = JsonSchema(
        type="object",

        # ── Core (always required) ────────────────────────────────────────────
        required=["outcome", "sentiment"],

        properties={

            # Core outcome — the primary business result of the call
            "outcome": {
                "type": "string",
                "enum": ["interested", "not_interested", "callback", "transferred", "opted_out"],
                "description": "The business outcome of the call from the customer's response",
            },
            "sentiment": {
                "type": "string",
                "enum": ["positive", "neutral", "negative"],
                "description": "Overall emotional tone of the customer during the call",
            },
            "lead_score": {
                "type": "integer",
                "minimum": 1,
                "maximum": 10,
                "description": "Lead quality 1-10. Only set when outcome is interested. Higher = hotter lead.",
            },

            # ── Summary ───────────────────────────────────────────────────────
            "call_summary": {
                "type": "string",
                "description": "Concise 2-3 sentence summary of the call",
            },
            "success_evaluation": {
                "type": "boolean",
                "description": "Simple pass/fail — was the call a success?",
            },
            "success_score": {
                "type": "number",
                "minimum": 1,
                "maximum": 10,
                "description": "Call success rated on a scale of 1-10",
            },
            "success_description": {
                "type": "string",
                "description": "Qualitative assessment of call performance",
            },

            # ── Appointment / Booking ─────────────────────────────────────────
            "appointment_booked": {
                "type": "boolean",
                "description": "Whether the customer booked an appointment",
            },
            "appointment_cancelled": {
                "type": "boolean",
                "description": "Whether an existing appointment was cancelled",
            },
            "appointment_rescheduled": {
                "type": "boolean",
                "description": "Whether an appointment was moved to a different time",
            },
            "booking_status": {
                "type": "string",
                "description": "Current status of the booking attempt",
            },
            "appointment_date": {
                "type": "string",
                "description": "Scheduled appointment date if booked",
            },
            "appointment_time": {
                "type": "string",
                "description": "Scheduled appointment time if booked",
            },
            "booking_details": {
                "type": "object",
                "description": "Complete booking information in structured format",
            },

            # ── Customer Feedback ─────────────────────────────────────────────
            "csat": {
                "type": "number",
                "minimum": 1,
                "maximum": 5,
                "description": "Customer satisfaction score 1-5 if expressed",
            },
            "nps_score": {
                "type": "integer",
                "minimum": 0,
                "maximum": 10,
                "description": "Net Promoter Score — likelihood to recommend (0-10)",
            },
            "customer_feedback_given": {
                "type": "boolean",
                "description": "Whether customer gave specific feedback or suggestions",
            },
            "customer_effort_score": {
                "type": "integer",
                "minimum": 1,
                "maximum": 7,
                "description": "How easy it was for the customer to get their issue resolved (1-7)",
            },
            "would_recommend": {
                "type": "boolean",
                "description": "Whether the customer said they would recommend the service",
            },
            "feedback_summary": {
                "type": "string",
                "description": "Detailed customer feedback and suggestions expressed during the call",
            },

            # ── Sales / Lead ──────────────────────────────────────────────────
            "sale_completed": {
                "type": "boolean",
                "description": "Whether a sale was successfully closed during the call",
            },
            "lead_qualified": {
                "type": "boolean",
                "description": "Whether the prospect meets qualification criteria for the product",
            },
            "revenue_amount": {
                "type": "number",
                "description": "Dollar/shilling amount of revenue generated from the call if discussed",
            },
            "upsell_opportunity": {
                "type": "boolean",
                "description": "Whether additional sales opportunities were identified",
            },
            "lead_status": {
                "type": "string",
                "description": "Current qualification status of the lead",
            },
            "product_interest_level": {
                "type": "string",
                "enum": ["high", "medium", "low", "none"],
                "description": "Level of interest shown in the product or service",
            },
            "discount_requested": {
                "type": "boolean",
                "description": "Whether the customer asked for a pricing discount",
            },
            "products_discussed": {
                "type": "array",
                "items": {"type": "string"},
                "description": "List of products or services discussed during the call",
            },

            # ── Support / Issue Resolution ────────────────────────────────────
            "issue_resolved": {
                "type": "boolean",
                "description": "Whether the customer's issue was resolved during the call",
            },
            "issue_severity": {
                "type": "string",
                "enum": ["critical", "high", "medium", "low"],
                "description": "Priority level of the customer's issue",
            },
            "support_ticket_created": {
                "type": "boolean",
                "description": "Whether a follow-up support ticket was created",
            },
            "time_to_resolution": {
                "type": "number",
                "description": "Minutes taken to resolve the customer's issue",
            },
            "issue_type": {
                "type": "string",
                "description": "Category of the support issue discussed",
            },
            "escalation_required": {
                "type": "boolean",
                "description": "Whether the issue needs escalation to a higher support tier",
            },
            "customer_frustrated": {
                "type": "boolean",
                "description": "Whether the customer expressed frustration during the call",
            },
            "troubleshooting_steps_taken": {
                "type": "integer",
                "description": "Number of troubleshooting steps attempted",
            },

            # ── Customer Questions ────────────────────────────────────────────
            "main_question_asked": {
                "type": "string",
                "description": "The most significant or representative question the customer asked during the call, verbatim or closely paraphrased. Null if no questions were asked.",
            },

            # ── QA / Compliance ───────────────────────────────────────────────
            "script_followed": {
                "type": "boolean",
                "description": "Whether the agent followed the prescribed call script",
            },
            "compliance_verified": {
                "type": "boolean",
                "description": "Whether all compliance requirements were met during the call",
            },
            "quality_score": {
                "type": "number",
                "minimum": 1,
                "maximum": 10,
                "description": "Overall call quality assessment score 1-10",
            },
            "supervisor_review_needed": {
                "type": "boolean",
                "description": "Whether this call requires supervisor review",
            },
            "appropriate_greeting": {
                "type": "boolean",
                "description": "Whether the agent used the proper opening greeting",
            },
            "excessive_hold_time": {
                "type": "boolean",
                "description": "Whether the customer experienced excessive hold time",
            },
            "call_recording_quality": {
                "type": "string",
                "enum": ["excellent", "good", "poor"],
                "description": "Quality of the call recording for review purposes",
            },
        },
    )

    return AnalysisPlan(
        structured_data_plan=StructuredDataPlan(
            enabled=True,
            schema_=schema,
        ),
    )


def _build_transcriber() -> CreateAssistantDtoTranscriber_Deepgram:
    """
    Deepgram Nova 2 transcriber — best accuracy for English phone calls.
    smart_format=True formats numbers, dates, and currency naturally.
    confidence_threshold=0.4 filters out low-confidence transcript noise.
    """
    return CreateAssistantDtoTranscriber_Deepgram(
        provider="deepgram",
        model="nova-2",
        language="en",
        smart_format=True,
        confidence_threshold=0.4,
    )


def _build_transcriber_update() -> UpdateAssistantDtoTranscriber_Deepgram:
    """Same as _build_transcriber but using the update DTO type."""
    return UpdateAssistantDtoTranscriber_Deepgram(
        provider="deepgram",
        model="nova-2",
        language="en",
        smart_format=True,
        confidence_threshold=0.4,
    )


def _build_artifact_plan(recording_enabled: bool) -> ArtifactPlan:
    """Configures call recording. Video is always off for voice-only campaigns."""
    return ArtifactPlan(
        recording_enabled=recording_enabled,
        video_recording_enabled=False,
    )


def _build_voicemail_detection(enabled: bool) -> VapiVoicemailDetectionPlan | None:
    """
    Vapi's built-in voicemail detection plan — hangs up automatically when
    voicemail is detected. Both `type` and `provider` are required by the SDK.
    Returns None when voicemail detection is disabled so the field is omitted.
    """
    if not enabled:
        return None
    return VapiVoicemailDetectionPlan(
        provider="vapi",
        type="audio",   # "audio" = detect voicemail by beep pattern; "transcript" = analyse speech
    )


# ─────────────────────────────────────────────────────────────────────────────
# Public API
# ─────────────────────────────────────────────────────────────────────────────

async def upload_file_to_vapi(content: bytes, filename: str) -> str:
    """
    Uploads a file to Vapi's Files API and returns the Vapi file ID.

    The file appears in the Vapi dashboard under Files. It is also injected
    into the assistant's system prompt so the AI can reference it during calls.

    Uses raw httpx because the SDK's files.create() requires a file-like object
    in a specific multipart format that is simpler to control directly.

    Raises VapiError on failure.
    """
    log.info("Uploading file to Vapi: %s (%d bytes)", filename, len(content))
    try:
        async with httpx.AsyncClient() as client:
            r = await client.post(
                "https://api.vapi.ai/file",
                headers={"Authorization": f"Bearer {settings.VAPI_API_KEY}"},
                files={"file": (filename, content, "text/plain")},
                timeout=30,
            )
        if r.status_code not in (200, 201):
            raise VapiError(r.status_code, r.text)
        file_id = r.json().get("id")
        log.info("Vapi file uploaded id=%s", file_id)
        return file_id
    except VapiError:
        raise
    except Exception as exc:
        log.error("upload_file_to_vapi error: %s", exc, exc_info=True)
        raise VapiError(None, str(exc)) from exc


def _build_system_prompt_with_kb(system_prompt: str, kb_content: str | None) -> str:
    """
    Appends the knowledge base content to the system prompt when present.
    GPT-4o will treat it as authoritative reference material during the call.
    """
    if not kb_content:
        return system_prompt
    return (
        f"{system_prompt}\n\n"
        "---\n"
        "## KNOWLEDGE BASE\n\n"
        "Use the information below to accurately answer any product questions "
        "the customer asks. Always prefer these facts over general knowledge.\n\n"
        f"{kb_content}"
    )


async def configure_inbound_phone_number(
    phone_number_id: str,
    assistant_id: str | None,
) -> dict:
    """
    Links or unlinks a Vapi assistant from a phone number for inbound calls.

    When assistant_id is provided, inbound calls to that number are routed to
    the assistant automatically. When assistant_id is None, the assistant is
    cleared and inbound calls fall through to Vapi's default behaviour.

    Uses raw httpx because the SDK's phone_numbers.update method requires
    specific typed DTOs that are simpler to bypass for this one field change.

    Raises VapiError on failure.
    """
    log.info(
        "Configuring inbound: phone_number_id=%s assistant_id=%s",
        phone_number_id, assistant_id or "cleared",
    )
    try:
        async with httpx.AsyncClient() as client:
            payload = {"assistantId": assistant_id}   # None serialises to null — clears the link
            r = await client.patch(
                f"https://api.vapi.ai/phone-number/{phone_number_id}",
                headers={
                    "Authorization": f"Bearer {settings.VAPI_API_KEY}",
                    "Content-Type": "application/json",
                },
                json=payload,
                timeout=30,
            )
        if r.status_code not in (200, 201):
            raise VapiError(r.status_code, r.text)
        result = r.json()
        log.info(
            "Inbound configured: phone_number_id=%s assistant_id=%s",
            phone_number_id, result.get("assistantId"),
        )
        return result
    except VapiError:
        raise
    except Exception as exc:
        log.error("configure_inbound_phone_number error: %s", exc, exc_info=True)
        raise VapiError(None, str(exc)) from exc


def _build_inbound_analysis_plan() -> AnalysisPlan:
    """
    Structured analysis plan tailored for inbound calls.

    Inbound calls are support/FAQ oriented — customers call in with questions.
    The schema captures resolution outcomes, call intent, and follow-up needs
    rather than the sales-oriented fields used on outbound campaigns.

    All extracted fields are stored in Call.analysis_data (JSONB) and power
    the inbound analytics dashboard.
    """
    schema = JsonSchema(
        type="object",
        required=["call_outcome", "sentiment"],
        properties={

            # Core outcome — what happened at the end of the call
            "call_outcome": {
                "type": "string",
                "enum": ["resolved", "escalated", "callback_scheduled", "transferred", "unresolved"],
                "description": "The outcome of the inbound call. 'resolved' = customer's question fully answered. 'escalated' = handed to a human agent. 'callback_scheduled' = RM will call back. 'transferred' = call transferred. 'unresolved' = question could not be answered.",
            },

            # Why did the customer call — primary intent classification
            "call_intent": {
                "type": "string",
                "enum": ["mortgage_inquiry", "loan_inquiry", "account_inquiry", "payment_inquiry", "complaint", "general_info", "other"],
                "description": "The primary reason the customer called in.",
            },

            # Emotional tone of the caller
            "sentiment": {
                "type": "string",
                "enum": ["positive", "neutral", "negative"],
                "description": "Overall emotional tone of the caller during the call.",
            },

            # The most significant question the customer asked — powers Top Questions widget
            "main_question_asked": {
                "type": "string",
                "description": "The most important or representative question the customer asked. Verbatim or closely paraphrased. Null if no clear question was asked.",
            },

            # Whether the agent resolved the issue without human handoff
            "issue_resolved": {
                "type": "boolean",
                "description": "Whether the customer's question or issue was fully resolved during the call.",
            },

            # Brief description of the resolution for QA review
            "resolution_summary": {
                "type": "string",
                "description": "2-3 sentence summary of how the issue was resolved, or why it could not be resolved.",
            },

            # Customer satisfaction expressed on the call
            "csat_score": {
                "type": "integer",
                "minimum": 1,
                "maximum": 5,
                "description": "Customer satisfaction score 1-5 if the customer expressed satisfaction during the call.",
            },

            # Frustration detection
            "customer_frustrated": {
                "type": "boolean",
                "description": "Whether the customer expressed frustration or anger during the call.",
            },

            # Escalation flag — used to calculate escalation rate
            "escalation_required": {
                "type": "boolean",
                "description": "Whether this call required or will require escalation to a human agent or supervisor.",
            },

            # Follow-up tracking — drives the follow-up workload widget
            "follow_up_required": {
                "type": "boolean",
                "description": "Whether a relationship manager needs to follow up with this customer after the call.",
            },
            "follow_up_type": {
                "type": "string",
                "enum": ["callback", "branch_visit", "document_request", "manager_review", "other"],
                "description": "The type of follow-up action required.",
            },

            # Product context — which HFB product was the call about
            "product_mentioned": {
                "type": "string",
                "description": "The specific HFB product or service the customer enquired about (e.g. 'Home Ownership Mortgage', 'Personal Loan', 'Savings Account').",
            },

            # Loan amount context — useful for RM briefing before callback
            "loan_amount_mentioned": {
                "type": "number",
                "description": "Loan or transaction amount discussed in UGX, if the customer mentioned a specific figure.",
            },
        },
    )

    return AnalysisPlan(
        structured_data_plan=StructuredDataPlan(
            enabled=True,
            schema_=schema,
        ),
    )


async def create_assistant(campaign_settings: dict, campaign_name: str) -> dict:
    """
    Creates a new Vapi assistant using the campaign's saved settings.

    Returns the full assistant object serialised to a plain dict — most
    importantly, the `id` field which must be saved as campaign.vapi_assistant_id.

    Raises VapiError if Vapi rejects the request.
    """
    s = campaign_settings or {}

    # Extract settings with sensible defaults for all POC campaigns
    agent_name    = s.get("agent_name", "Maya")
    first_message = s.get("first_message", f"Hello, this is {agent_name}. How are you today?")
    system_prompt = s.get("system_prompt", f"You are {agent_name}, a friendly AI assistant.")
    voice_speed   = float(s.get("voice_speed", 1.0))
    max_duration  = int(s.get("max_call_duration", 600))          # 10 minutes default
    recording     = bool(s.get("recording_enabled", False))
    voicemail     = bool(s.get("voicemail_detection", True))
    kb_content    = s.get("knowledge_base_content")               # Injected into system prompt

    # Append knowledge base to system prompt so GPT-4o references it during calls
    full_prompt   = _build_system_prompt_with_kb(system_prompt, kb_content)

    # Vapi enforces a 40-character maximum on assistant names
    display_name  = f"{agent_name} — {campaign_name}"[:40]

    log.info("Creating Vapi assistant name=%s kb=%s", display_name, "yes" if kb_content else "no")

    try:
        client = _make_client()
        assistant = await client.assistants.create(
            name=display_name,
            first_message=first_message,
            max_duration_seconds=float(max_duration),
            model=_build_openai_model(full_prompt),
            voice=_build_elevenlabs_voice(voice_speed),
            transcriber=_build_transcriber(),
            voicemail_detection=_build_voicemail_detection(voicemail),
            artifact_plan=_build_artifact_plan(recording),
            analysis_plan=_build_analysis_plan(),
            background_sound="office",  # Subtle office ambience adds realism on calls
        )
    except ApiError as exc:
        log.error(
            "Vapi create_assistant failed status=%s body=%s",
            exc.status_code, exc.body,
        )
        raise VapiError(exc.status_code, exc.body) from exc
    except Exception as exc:
        # Catches pydantic ValidationError and any other unexpected SDK errors
        log.error("Vapi create_assistant unexpected error: %s", exc, exc_info=True)
        raise VapiError(None, str(exc)) from exc

    log.info("Vapi assistant created id=%s", assistant.id)
    # Return as a plain dict so callers stay decoupled from the SDK response type
    return assistant.dict()


async def update_assistant(
    assistant_id: str,
    campaign_settings: dict,
    campaign_name: str,
) -> dict:
    """
    Updates an existing Vapi assistant with the latest campaign settings.

    Called automatically when a client admin saves campaign settings and a Vapi
    assistant already exists for this campaign.

    Raises VapiError if Vapi rejects the request or the assistant is not found.
    """
    s = campaign_settings or {}

    agent_name    = s.get("agent_name", "Maya")
    first_message = s.get("first_message", f"Hello, this is {agent_name}. How are you today?")
    system_prompt = s.get("system_prompt", f"You are {agent_name}, a friendly AI assistant.")
    voice_speed   = float(s.get("voice_speed", 1.0))
    max_duration  = int(s.get("max_call_duration", 600))
    recording     = bool(s.get("recording_enabled", False))
    voicemail     = bool(s.get("voicemail_detection", True))
    kb_content    = s.get("knowledge_base_content")

    full_prompt   = _build_system_prompt_with_kb(system_prompt, kb_content)
    display_name  = f"{agent_name} — {campaign_name}"[:40]

    log.info("Updating Vapi assistant id=%s kb=%s", assistant_id, "yes" if kb_content else "no")

    # The update DTO uses types from the assistants sub-package — different
    # classes but identical structure to the create equivalents.
    try:
        client = _make_client()
        assistant = await client.assistants.update(
            id=assistant_id,
            name=display_name,
            first_message=first_message,
            max_duration_seconds=float(max_duration),
            model=UpdateAssistantDtoModel_Openai(
                provider="openai",
                model="gpt-4o",
                messages=[OpenAiMessage(role="system", content=full_prompt)],
                temperature=0.7,
            ),
            voice=UpdateAssistantDtoVoice_11Labs(
                provider="11labs",
                voice_id="EXAVITQu4vr4xnSDxMaL",
                speed=voice_speed,
            ),
            transcriber=_build_transcriber_update(),
            voicemail_detection=_build_voicemail_detection(voicemail),
            artifact_plan=_build_artifact_plan(recording),
            analysis_plan=_build_analysis_plan(),
            background_sound="office",
        )
    except ApiError as exc:
        log.error(
            "Vapi update_assistant failed id=%s status=%s body=%s",
            assistant_id, exc.status_code, exc.body,
        )
        raise VapiError(exc.status_code, exc.body) from exc
    except Exception as exc:
        log.error("Vapi update_assistant unexpected error id=%s: %s", assistant_id, exc, exc_info=True)
        raise VapiError(None, str(exc)) from exc

    log.info("Vapi assistant updated id=%s", assistant.id)
    return assistant.dict()


async def create_inbound_assistant(agent_settings: dict, agent_name: str) -> dict:
    """
    Creates a new Vapi assistant configured for inbound calls.

    Uses the inbound-specific analysis plan (resolution/intent focused) instead
    of the outbound plan (lead/sales focused). No voicemail detection — inbound
    callers always connect immediately.

    Returns the full assistant dict; caller must save assistant.id as
    InboundAgent.vapi_assistant_id.

    Raises VapiError if Vapi rejects the request.
    """
    s = agent_settings or {}

    agent_display_name = s.get("agent_name", "Maya")
    first_message      = s.get("first_message", f"Hello, thank you for calling. This is {agent_display_name}. How can I help you today?")
    system_prompt      = s.get("system_prompt", f"You are {agent_display_name}, a helpful assistant. Answer the caller's questions accurately and professionally.")
    voice_speed        = float(s.get("voice_speed", 1.0))
    max_duration       = int(s.get("max_call_duration", 600))
    recording          = bool(s.get("recording_enabled", False))
    kb_content         = s.get("knowledge_base_content")

    full_prompt  = _build_system_prompt_with_kb(system_prompt, kb_content)
    display_name = f"{agent_display_name} — {agent_name}"[:40]

    log.info("Creating inbound Vapi assistant name=%s kb=%s", display_name, "yes" if kb_content else "no")

    try:
        client = _make_client()
        assistant = await client.assistants.create(
            name=display_name,
            first_message=first_message,
            max_duration_seconds=float(max_duration),
            model=_build_openai_model(full_prompt),
            voice=_build_elevenlabs_voice(voice_speed),
            transcriber=_build_transcriber(),
            voicemail_detection=None,      # Inbound callers always connect — no voicemail detection needed
            artifact_plan=_build_artifact_plan(recording),
            analysis_plan=_build_inbound_analysis_plan(),
            background_sound="office",
        )
    except ApiError as exc:
        log.error("Vapi create_inbound_assistant failed status=%s body=%s", exc.status_code, exc.body)
        raise VapiError(exc.status_code, exc.body) from exc
    except Exception as exc:
        log.error("Vapi create_inbound_assistant unexpected error: %s", exc, exc_info=True)
        raise VapiError(None, str(exc)) from exc

    log.info("Vapi inbound assistant created id=%s", assistant.id)
    return assistant.dict()


async def update_inbound_assistant(assistant_id: str, agent_settings: dict, agent_name: str) -> dict:
    """
    Updates an existing inbound Vapi assistant with the latest agent settings.

    Raises VapiError if Vapi rejects the request or the assistant is not found.
    """
    s = agent_settings or {}

    agent_display_name = s.get("agent_name", "Maya")
    first_message      = s.get("first_message", f"Hello, thank you for calling. This is {agent_display_name}. How can I help you today?")
    system_prompt      = s.get("system_prompt", f"You are {agent_display_name}, a helpful assistant.")
    voice_speed        = float(s.get("voice_speed", 1.0))
    max_duration       = int(s.get("max_call_duration", 600))
    recording          = bool(s.get("recording_enabled", False))
    kb_content         = s.get("knowledge_base_content")

    full_prompt  = _build_system_prompt_with_kb(system_prompt, kb_content)
    display_name = f"{agent_display_name} — {agent_name}"[:40]

    log.info("Updating inbound Vapi assistant id=%s kb=%s", assistant_id, "yes" if kb_content else "no")

    try:
        client = _make_client()
        assistant = await client.assistants.update(
            id=assistant_id,
            name=display_name,
            first_message=first_message,
            max_duration_seconds=float(max_duration),
            model=UpdateAssistantDtoModel_Openai(
                provider="openai",
                model="gpt-4o",
                messages=[OpenAiMessage(role="system", content=full_prompt)],
                temperature=0.7,
            ),
            voice=UpdateAssistantDtoVoice_11Labs(
                provider="11labs",
                voice_id="EXAVITQu4vr4xnSDxMaL",
                speed=voice_speed,
            ),
            transcriber=_build_transcriber_update(),
            voicemail_detection=None,
            artifact_plan=_build_artifact_plan(recording),
            analysis_plan=_build_inbound_analysis_plan(),
            background_sound="office",
        )
    except ApiError as exc:
        log.error("Vapi update_inbound_assistant failed id=%s status=%s body=%s", assistant_id, exc.status_code, exc.body)
        raise VapiError(exc.status_code, exc.body) from exc
    except Exception as exc:
        log.error("Vapi update_inbound_assistant unexpected error id=%s: %s", assistant_id, exc, exc_info=True)
        raise VapiError(None, str(exc)) from exc

    log.info("Vapi inbound assistant updated id=%s", assistant.id)
    return assistant.dict()


async def create_vapi_campaign(
    name: str,
    assistant_id: str,
    phone_number_id: str,
    contacts: list[dict],
    platform_campaign_id: str,
    schedule_plan: "SchedulePlan | None" = None,
) -> dict:
    """
    Creates a Vapi campaign with the given contacts.

    Vapi's campaign API handles concurrency (respects account limits), automatic
    retries, and calling window scheduling — we do not need to manage any of this
    ourselves. All contacts are submitted in a single API call.

    Each contact is passed as a CreateCustomerDto with assistant_overrides.metadata
    containing platform_campaign_id so our webhook can route calls back to the
    correct campaign.

    contacts must be a list of dicts with keys:
      number  — E.164 phone number (required)
      name    — contact display name (optional)

    Returns the Vapi campaign object as a plain dict. The 'id' field is the
    Vapi campaign ID and must be stored as campaign.vapi_campaign_id.

    Raises VapiError on failure.
    """
    log.info(
        "Creating Vapi campaign name=%s assistant=%s phone_number=%s contacts=%d",
        name, assistant_id, phone_number_id, len(contacts),
    )

    # Build customer list — metadata per customer routes webhook calls back to us
    customers = [
        CreateCustomerDto(
            number=c["number"],
            name=c.get("name") or "",
            assistant_overrides=AssistantOverrides(
                metadata={"platform_campaign_id": platform_campaign_id},
            ),
        )
        for c in contacts
    ]

    try:
        client = _make_client()
        campaign = await client.campaigns.campaign_controller_create(
            name=name[:255],           # Vapi enforces a max name length
            assistant_id=assistant_id,
            phone_number_id=phone_number_id,
            customers=customers,
            # schedule_plan is None when launching immediately (Vapi starts right away)
            schedule_plan=schedule_plan,
        )
    except ApiError as exc:
        log.error(
            "Vapi create_vapi_campaign failed status=%s body=%s",
            exc.status_code, exc.body,
        )
        raise VapiError(exc.status_code, exc.body) from exc
    except Exception as exc:
        log.error("Vapi create_vapi_campaign unexpected error: %s", exc, exc_info=True)
        raise VapiError(None, str(exc)) from exc

    log.info("Vapi campaign created id=%s", campaign.id)
    return campaign.dict()


async def end_vapi_campaign(vapi_campaign_id: str) -> dict:
    """
    Ends a Vapi campaign by setting its status to 'ended'.

    This stops all scheduled (not yet dialled) calls immediately. Calls that
    are already in progress are allowed to complete naturally — their webhooks
    will still fire and our database will be updated accordingly.

    Called when an operator pauses or cancels an outbound campaign so that Vapi
    stops queuing new calls for contacts not yet reached.

    Raises VapiError on failure. If the campaign is already ended, Vapi returns
    a 400 — callers should handle this gracefully.
    """
    log.info("Ending Vapi campaign id=%s", vapi_campaign_id)

    try:
        client = _make_client()
        campaign = await client.campaigns.campaign_controller_update(
            vapi_campaign_id,
            status="ended",
        )
    except ApiError as exc:
        log.error(
            "Vapi end_vapi_campaign failed id=%s status=%s body=%s",
            vapi_campaign_id, exc.status_code, exc.body,
        )
        raise VapiError(exc.status_code, exc.body) from exc
    except Exception as exc:
        log.error("Vapi end_vapi_campaign unexpected error id=%s: %s", vapi_campaign_id, exc, exc_info=True)
        raise VapiError(None, str(exc)) from exc

    log.info("Vapi campaign ended id=%s", vapi_campaign_id)
    return campaign.dict()


async def fetch_calls(assistant_id: str) -> list[dict]:
    """
    Fetches all call records from Vapi for a given assistant.

    Used by the manual sync endpoint to import calls that the webhook may have
    missed (e.g. if the backend was temporarily down during a campaign).

    Paginates automatically using created_at_gt cursor-based pagination until
    all calls are retrieved. Returns a flat list of call dicts.

    Raises VapiError if any Vapi request fails.
    """
    log.info("Fetching calls from Vapi for assistant_id=%s", assistant_id)

    all_calls: list[dict] = []
    # Cursor: the created_at timestamp of the last call we received
    last_created_at: datetime | None = None

    try:
        client = _make_client()

        while True:
            # Build pagination params — on the first page there is no cursor
            kwargs: dict = {
                "assistant_id": assistant_id,
                "limit": float(CALLS_PAGE_LIMIT),
            }
            if last_created_at is not None:
                # Fetch only calls created after the last one we already have
                kwargs["created_at_gt"] = last_created_at

            page: list = await client.calls.list(**kwargs)

            if not page:
                break  # No more calls — we have everything

            # Convert SDK Call objects to plain dicts so callers are decoupled
            for call in page:
                all_calls.append(call.dict())

            # Advance cursor to the created_at of the last call on this page
            last_call = page[-1]
            last_created_at = last_call.created_at

            # If we got fewer than the page limit, this was the final page
            if len(page) < CALLS_PAGE_LIMIT:
                break

    except ApiError as exc:
        log.error(
            "Vapi fetch_calls failed status=%s body=%s",
            exc.status_code, exc.body,
        )
        raise VapiError(exc.status_code, exc.body) from exc

    log.info(
        "Fetched %d calls from Vapi for assistant_id=%s",
        len(all_calls), assistant_id,
    )
    return all_calls
