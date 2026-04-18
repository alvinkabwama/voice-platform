# models.py
# ─────────────────────────────────────────────────────────────────────────────
# Defines the SQLAlchemy ORM models — one class per database table.
#
# ORM (Object Relational Mapper) means we interact with the database using
# Python objects instead of raw SQL. For example, instead of writing:
#   SELECT * FROM users WHERE email = 'x@y.com'
# we write:
#   db.execute(select(User).where(User.email == 'x@y.com'))
#
# Tables in this file:
#   Organisation  → organisations table (Octech, HFB, Stanbic)
#   User          → users table (login accounts)
#   Campaign      → campaigns table (a single outreach campaign)
#   Call          → calls table (individual call records, up to 5,000+)
# ─────────────────────────────────────────────────────────────────────────────

import uuid
from datetime import datetime, timezone
from sqlalchemy import String, Integer, Float, Text, ForeignKey, DateTime, UniqueConstraint
from sqlalchemy.dialects.postgresql import UUID, JSONB  # PostgreSQL-specific column types
from sqlalchemy.orm import Mapped, mapped_column, relationship
from app.database import Base


class Organisation(Base):
    """
    Represents a company using the platform.
    role='admin' means Octech (can see everything).
    role='client' means a bank like HFB or Stanbic (can only see their own data).
    """
    __tablename__ = "organisations"

    # UUID primary key — globally unique ID, safer than an integer sequence
    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    name: Mapped[str] = mapped_column(String(255), nullable=False)         # e.g. "Housing Finance Bank Uganda"
    slug: Mapped[str] = mapped_column(String(100), unique=True, nullable=False)  # e.g. "hfb" — used in URLs/lookups
    role: Mapped[str] = mapped_column(String(50), default="client")        # "admin" or "client"
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=lambda: datetime.now(timezone.utc))

    # Relationships — SQLAlchemy will automatically load these when accessed
    users: Mapped[list["User"]] = relationship("User", back_populates="organisation")
    campaigns: Mapped[list["Campaign"]] = relationship("Campaign", back_populates="organisation")
    inbound_agent: Mapped["InboundAgent"] = relationship("InboundAgent", back_populates="organisation", uselist=False)


class User(Base):
    """
    A login account. Each user belongs to exactly one organisation.
    user.role is their role within their org (admin = full access, analyst = read-only).
    """
    __tablename__ = "users"

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)

    # Foreign key — links this user to their organisation
    organisation_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("organisations.id"), nullable=False)
    email: Mapped[str] = mapped_column(String(255), unique=True, nullable=False)

    # Stored as a bcrypt hash — we never store plain-text passwords
    password_hash: Mapped[str] = mapped_column(String(255), nullable=False)
    full_name: Mapped[str] = mapped_column(String(255), nullable=True)
    role: Mapped[str] = mapped_column(String(50), default="admin")  # org-level role: admin or analyst
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=lambda: datetime.now(timezone.utc))

    # Back-reference to the Organisation object
    organisation: Mapped["Organisation"] = relationship("Organisation", back_populates="users")


class Campaign(Base):
    """
    An outreach campaign — e.g. "HFB Home Ownership Mortgage Q1 2026".
    One organisation can have multiple campaigns over time.
    """
    __tablename__ = "campaigns"

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    organisation_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("organisations.id"), nullable=False)
    name: Mapped[str] = mapped_column(String(255), nullable=False)          # Campaign display name
    product: Mapped[str] = mapped_column(String(255), nullable=True)        # Product being promoted
    description: Mapped[str] = mapped_column(Text, nullable=True)
    status: Mapped[str] = mapped_column(String(50), default="completed")    # e.g. "running", "completed"
    total_contacts: Mapped[int] = mapped_column(Integer, default=0)         # How many people were called
    started_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=True)
    completed_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=lambda: datetime.now(timezone.utc))

    # The Vapi phone number ID used to make outbound calls for this campaign.
    # Found via GET /phone-numbers on the Vapi API. For the POC there is one
    # number: cc984b85-4a92-40e2-af8e-e394e75cdcfc (+19047060468).
    vapi_phone_number_id: Mapped[str] = mapped_column(String(255), nullable=True)

    # The ID of the Vapi assistant linked to this campaign.
    # Set by an Octech admin after creating the assistant in the Vapi dashboard.
    # Used to label incoming webhook calls and, in the future, to create assistants
    # programmatically via the Vapi API.
    vapi_assistant_id: Mapped[str] = mapped_column(String(255), nullable=True)

    # The ID of the Vapi campaign created when this campaign is launched.
    # Vapi's campaign API handles concurrency, retries, and scheduling automatically.
    # Stored so we can end the Vapi campaign when pausing or cancelling.
    # A new Vapi campaign is created on every fresh Launch (after pause/reset).
    vapi_campaign_id: Mapped[str] = mapped_column(String(255), nullable=True)

    # Campaign agent/voice configuration stored as a flexible JSON object.
    # Keys: agent_name, first_message, system_prompt, voice_speed, voice_volume,
    #       max_call_duration, voicemail_detection, recording_enabled,
    #       recording_format, opt_out_phrase
    # Using JSONB so we can add new config fields later without schema migrations.
    settings: Mapped[dict] = mapped_column(JSONB, nullable=False, default=dict)

    organisation: Mapped["Organisation"] = relationship("Organisation", back_populates="campaigns")
    calls: Mapped[list["Call"]] = relationship("Call", back_populates="campaign")


class Contact(Base):
    """
    A single person to be called in a campaign.
    Uploaded via CSV — one row per contact.

    status lifecycle:
      pending  → not yet called (default after upload)
      dialling → call has been fired to Vapi, waiting for outcome
      called   → call completed (answered or unanswered — check the linked Call record)
      failed   → Vapi rejected the call request entirely (bad number, API error)
      skipped  → excluded from launch (e.g. duplicate, opted out, bad number format)
    """
    __tablename__ = "contacts"

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    organisation_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("organisations.id"), nullable=False)
    campaign_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("campaigns.id"), nullable=False)
    name: Mapped[str] = mapped_column(String(255), nullable=True)          # Contact's full name
    phone_number: Mapped[str] = mapped_column(String(50), nullable=False)  # E.164 format e.g. +256700123456
    status: Mapped[str] = mapped_column(String(50), default="pending")     # pending/dialling/called/failed/skipped
    skip_reason: Mapped[str] = mapped_column(String(255), nullable=True)   # Why status=skipped (e.g. "invalid number")
    vapi_call_id: Mapped[str] = mapped_column(String(255), nullable=True)  # Set when Vapi accepts the call
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=lambda: datetime.now(timezone.utc))


class SuppressionList(Base):
    """
    Phone numbers that must never be called again for an organisation.
    Added manually by admins, in bulk via CSV, or automatically by the webhook
    when a contact says the opt-out phrase during a call (outcome == 'opted_out').

    reason values:
      'manual'     — added by an admin on the Compliance page
      'opted_out'  — customer said the opt-out phrase; auto-inserted by the webhook
      'csv_upload' — bulk-added via CSV on the Compliance page

    The unique constraint prevents a number being suppressed twice for the same org.
    """
    __tablename__ = "suppression_list"
    __table_args__ = (
        UniqueConstraint("organisation_id", "phone_number", name="uq_suppression_org_phone"),
    )

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    organisation_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("organisations.id"), nullable=False)
    phone_number: Mapped[str] = mapped_column(String(50), nullable=False)
    reason: Mapped[str] = mapped_column(String(100), nullable=False, default="manual")
    added_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=lambda: datetime.now(timezone.utc))
    # Null when auto-inserted by the webhook (no user initiated the action)
    added_by_user_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("users.id"), nullable=True)

    added_by: Mapped["User"] = relationship("User", foreign_keys=[added_by_user_id])


class InboundAgent(Base):
    """
    The always-on inbound call agent for an organisation.
    One per organisation — answers every inbound call on the linked phone number
    indefinitely, unlike campaigns which are time-boxed outbound efforts.

    Vapi routes calls to this assistant when someone dials vapi_phone_number_id.
    Analytics are derived from the Call rows where direction='inbound'.
    """
    __tablename__ = "inbound_agents"

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    organisation_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("organisations.id"), nullable=False)
    name: Mapped[str] = mapped_column(String(255), nullable=False, default="Inbound Agent")

    # Vapi assistant linked to this inbound agent — created via push-to-vapi
    vapi_assistant_id: Mapped[str] = mapped_column(String(255), nullable=True)

    # Vapi phone number ID that routes inbound calls to this assistant
    vapi_phone_number_id: Mapped[str] = mapped_column(String(255), nullable=True)

    # Whether inbound is currently live on the phone number
    is_active: Mapped[bool] = mapped_column(default=False)

    # Agent config: agent_name, first_message, system_prompt, voice_speed,
    # recording_enabled, knowledge_base_content, knowledge_base_file_id, etc.
    settings: Mapped[dict] = mapped_column(JSONB, nullable=False, default=dict)

    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=lambda: datetime.now(timezone.utc))

    organisation: Mapped["Organisation"] = relationship("Organisation", back_populates="inbound_agent")
    calls: Mapped[list["Call"]] = relationship("Call", back_populates="inbound_agent")


class AuditLog(Base):
    """
    Immutable record of every significant admin action on the platform.
    Written before or during the same DB commit as the action itself.

    action format:  "<entity>.<verb>"  e.g. "campaign.launch", "user.create"
    entity_name is denormalised at write-time so entries remain readable
    even after the referenced entity is deleted.
    """
    __tablename__ = "audit_log"

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    organisation_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("organisations.id"), nullable=False)

    # Null for system-initiated actions (e.g. webhook auto-suppress on opted_out)
    user_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )

    # action identifier: entity.verb
    action: Mapped[str] = mapped_column(String(100), nullable=False)

    # The type and ID of the thing being acted on
    entity_type: Mapped[str] = mapped_column(String(50), nullable=True)
    entity_id: Mapped[str] = mapped_column(String(255), nullable=True)

    # Human-readable name captured at action time — stays correct after rename/delete
    entity_name: Mapped[str] = mapped_column(String(255), nullable=True)

    # Optional extra context — e.g. {"status_before": "running", "status_after": "paused"}
    details: Mapped[dict] = mapped_column(JSONB, nullable=True)

    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=lambda: datetime.now(timezone.utc)
    )

    actor: Mapped["User"] = relationship("User", foreign_keys=[user_id])


class Call(Base):
    """
    A single call record — one row per call, inbound or outbound.
    This is the most important table; all analytics are derived from it.

    direction='outbound' — call was launched by the platform to a contact in a campaign
    direction='inbound'  — customer called in; belongs to an InboundAgent, not a campaign

    Key fields:
      status   — whether the call was answered or not
      outcome  — what happened when answered (outbound: interested/not_interested etc.;
                 inbound: resolved/escalated/callback_scheduled etc.)
      transcript — full conversation stored as JSON array of {speaker, text, timestamp}
      lead_score — only set for outbound 'interested' outcome (6–10)
      sentiment  — only set for answered calls (positive, neutral, negative)
    """
    __tablename__ = "calls"

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    organisation_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("organisations.id"), nullable=False)

    # Outbound calls: campaign_id is set, inbound_agent_id is null
    # Inbound calls:  campaign_id is null, inbound_agent_id is set
    campaign_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("campaigns.id"), nullable=True)
    inbound_agent_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("inbound_agents.id"), nullable=True)

    # 'outbound' (default) or 'inbound' — set from Vapi's call.type in the webhook
    direction: Mapped[str] = mapped_column(String(20), nullable=False, default="outbound")

    contact_name: Mapped[str] = mapped_column(String(255), nullable=True)   # Person who was called / caller's name
    phone_number: Mapped[str] = mapped_column(String(50), nullable=True)    # Their phone number
    status: Mapped[str] = mapped_column(String(50), nullable=True)          # "answered" or "unanswered"
    outcome: Mapped[str] = mapped_column(String(100), nullable=True)        # outbound: "interested" etc.; inbound: "resolved" etc.
    duration_seconds: Mapped[int] = mapped_column(Integer, nullable=True)   # Call length in seconds (null if unanswered)
    cost_usd: Mapped[float] = mapped_column(Float, nullable=True)           # Cost of this call in USD

    # JSONB stores the transcript as a JSON array directly in PostgreSQL.
    # Example: [{"speaker": "Maya", "text": "Hello...", "timestamp": "09:14:32"}, ...]
    transcript: Mapped[dict] = mapped_column(JSONB, nullable=True)

    summary: Mapped[str] = mapped_column(Text, nullable=True)               # AI-generated summary of the call
    sentiment: Mapped[str] = mapped_column(String(50), nullable=True)       # "positive", "neutral", "negative"
    lead_score: Mapped[int] = mapped_column(Integer, nullable=True)         # 6–10, only for outbound interested calls

    # Full structured analytics blob from Vapi's analysis plan.
    # Outbound and inbound use different schemas — outbound has lead/sales fields,
    # inbound has resolution/intent fields. Both are stored here in full.
    analysis_data: Mapped[dict] = mapped_column(JSONB, nullable=True)
    called_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=lambda: datetime.now(timezone.utc))

    # Recording URLs populated from Vapi's end-of-call-report webhook.
    # recording_url        — mono channel (standard playback)
    # stereo_recording_url — stereo channel (two tracks: agent + customer separated)
    recording_url: Mapped[str] = mapped_column(Text, nullable=True)
    stereo_recording_url: Mapped[str] = mapped_column(Text, nullable=True)

    # The unique call ID assigned by Vapi — stored to prevent duplicate inserts
    # if Vapi retries a webhook delivery. Null for calls inserted via seed scripts.
    vapi_call_id: Mapped[str] = mapped_column(String(255), nullable=True, unique=True)

    campaign: Mapped["Campaign"] = relationship("Campaign", back_populates="calls")
    inbound_agent: Mapped["InboundAgent"] = relationship("InboundAgent", back_populates="calls")
