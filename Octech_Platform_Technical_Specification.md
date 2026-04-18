# Octech AI Voice Platform — Complete Technical Specification

**Version:** 1.0  
**Date:** April 2026  
**Purpose:** Full build specification for Claude Code  
**Classification:** Internal — Engineering Use Only

---

## Table of Contents

1. [Platform Overview](#1-platform-overview)
2. [Technology Stack](#2-technology-stack)
3. [Repository Structure](#3-repository-structure)
4. [Database Schema](#4-database-schema)
5. [Backend Services — Detailed Specification](#5-backend-services)
6. [Frontend Modules — Detailed Specification](#6-frontend-modules)
7. [External Provider Integrations](#7-external-provider-integrations)
8. [Security Implementation](#8-security-implementation)
9. [Environment Variables](#9-environment-variables)
10. [API Reference](#10-api-reference)
11. [Testing Requirements](#11-testing-requirements)
12. [Deployment Configuration](#12-deployment-configuration)

---

## 1. Platform Overview

Octech is a multi-tenant SaaS platform that enables banks and financial institutions to run AI-powered outbound voice campaigns and handle inbound customer calls. Bank clients interact only with the Octech dashboard. Octech manages all connections to underlying voice AI providers, telephony providers, and voice cloning services.

### 1.1 Core Capabilities

- **Outbound campaigns:** Upload customer CSV, configure AI script, launch campaign, monitor live, download report
- **Inbound handling:** Always-on AI agent answers customer calls 24/7, logs transcripts and outcomes
- **Voice cloning:** Custom Ugandan English voice cloned from client audio and used on all calls
- **Multi-tenancy:** Complete data isolation between client organisations at the database layer
- **Analytics:** Real-time campaign dashboard, transcript search, recording playback, outcome reporting

### 1.2 Architecture Pattern

```
[Bank Client Browser]
        |
        v
[Octech Next.js Frontend]
        |
        v
[API Gateway — FastAPI]
        |
   ┌────┴────┐
   |         |
[Auth]  [Campaign Manager]
           |
    [Voice Provider Adapter]  ←→  [Vapi API]
           |
    [Webhook Handler]          ←→  [Vapi Webhooks]
           |
    [Analytics Service]
           |
    [File & Data Service]      ←→  [Cloudflare R2]
           |
    [Voice Clone Manager]      ←→  [ElevenLabs API / Cartesia API]
```

### 1.3 Multi-Tenancy Model

- Every database row carries an `organisation_id` foreign key
- PostgreSQL Row Level Security (RLS) enforces isolation at the database layer
- Application layer also filters by `organisation_id` on every query
- File storage uses per-organisation folder paths in R2
- API keys are scoped per organisation and stored as bcrypt hashes

---

## 2. Technology Stack

### 2.1 Backend

| Layer | Technology | Version | Reason |
|---|---|---|---|
| Language | Python | 3.11+ | First-class SDKs for all voice AI providers |
| API Framework | FastAPI | 0.110+ | Async, performant, automatic OpenAPI docs |
| ORM | SQLAlchemy | 2.0+ | Async support, Supabase compatible |
| Task Queue | Celery | 5.3+ | Campaign scheduling, retry logic |
| Message Broker | Redis | 7.0+ | Celery broker + caching |
| Database | PostgreSQL via Supabase | 15+ | RLS built-in, real-time subscriptions |
| Auth | python-jose + passlib | latest | JWT tokens, bcrypt hashing |
| HTTP Client | httpx | 0.27+ | Async HTTP for provider API calls |
| File Processing | pandas + chardet | latest | CSV parsing and encoding detection |
| Encryption | cryptography | latest | AES-256 for file encryption |

### 2.2 Frontend

| Layer | Technology | Version | Reason |
|---|---|---|---|
| Framework | Next.js | 14+ | App Router, SSR, TypeScript support |
| Language | TypeScript | 5+ | Type safety across all components |
| UI Components | shadcn/ui + Tailwind CSS | latest | Consistent design system |
| State Management | Zustand | 4+ | Lightweight global state |
| Data Fetching | TanStack Query | 5+ | Caching, background refetch, mutations |
| Forms | React Hook Form + Zod | latest | Validation with TypeScript inference |
| Charts | Recharts | 2+ | Campaign analytics visualisations |
| Audio Player | wavesurfer.js | 7+ | In-browser recording playback |
| Table | TanStack Table | 8+ | Transcript and outcome tables |
| Real-time | Supabase Realtime | latest | Live campaign progress updates |

### 2.3 Infrastructure

| Component | Service | Notes |
|---|---|---|
| Hosting | Railway (Phase 1) | Fast deployment, managed |
| Database | Supabase | PostgreSQL with RLS and Realtime |
| File Storage | Cloudflare R2 | S3-compatible, per-org isolation |
| CDN | Cloudflare | Recording delivery |
| Cache/Queue | Upstash Redis | Serverless Redis |
| Secrets | Railway environment + Doppler | Never in code |
| Monitoring | Sentry (errors) + Grafana (metrics) | |
| Email | Resend | Transactional email |

---

## 3. Repository Structure

```
octech-platform/
├── backend/
│   ├── app/
│   │   ├── main.py                    # FastAPI app entry point
│   │   ├── config.py                  # Settings from environment
│   │   ├── database.py                # SQLAlchemy async engine
│   │   ├── dependencies.py            # FastAPI dependency injection
│   │   │
│   │   ├── models/                    # SQLAlchemy ORM models
│   │   │   ├── organisation.py
│   │   │   ├── user.py
│   │   │   ├── campaign.py
│   │   │   ├── call.py
│   │   │   ├── voice_clone.py
│   │   │   ├── suppression.py
│   │   │   └── audit_log.py
│   │   │
│   │   ├── schemas/                   # Pydantic request/response models
│   │   │   ├── auth.py
│   │   │   ├── campaign.py
│   │   │   ├── call.py
│   │   │   └── voice.py
│   │   │
│   │   ├── routers/                   # FastAPI route handlers
│   │   │   ├── auth.py
│   │   │   ├── organisations.py
│   │   │   ├── users.py
│   │   │   ├── campaigns.py
│   │   │   ├── calls.py
│   │   │   ├── voices.py
│   │   │   ├── analytics.py
│   │   │   ├── webhooks.py
│   │   │   └── files.py
│   │   │
│   │   ├── services/                  # Business logic
│   │   │   ├── auth_service.py
│   │   │   ├── campaign_service.py
│   │   │   ├── voice_adapter/
│   │   │   │   ├── base.py            # Abstract adapter interface
│   │   │   │   ├── vapi_adapter.py    # Vapi implementation
│   │   │   │   └── factory.py         # Returns correct adapter
│   │   │   ├── voice_clone_service.py
│   │   │   ├── file_service.py
│   │   │   ├── analytics_service.py
│   │   │   └── webhook_service.py
│   │   │
│   │   ├── tasks/                     # Celery async tasks
│   │   │   ├── celery_app.py
│   │   │   ├── campaign_tasks.py      # Dial queue, retries
│   │   │   └── cleanup_tasks.py       # CSV purge, data retention
│   │   │
│   │   └── middleware/
│   │       ├── auth_middleware.py
│   │       ├── rls_middleware.py
│   │       └── rate_limit_middleware.py
│   │
│   ├── migrations/                    # Alembic database migrations
│   ├── tests/
│   ├── requirements.txt
│   └── Dockerfile
│
├── frontend/
│   ├── app/                           # Next.js App Router
│   │   ├── (auth)/
│   │   │   ├── login/page.tsx
│   │   │   └── reset-password/page.tsx
│   │   ├── (dashboard)/
│   │   │   ├── layout.tsx
│   │   │   ├── page.tsx               # Dashboard home
│   │   │   ├── campaigns/
│   │   │   │   ├── page.tsx           # Campaign list
│   │   │   │   ├── new/page.tsx       # Create campaign
│   │   │   │   └── [id]/
│   │   │   │       ├── page.tsx       # Campaign detail / live view
│   │   │   │       └── results/page.tsx
│   │   │   ├── voices/page.tsx
│   │   │   ├── analytics/page.tsx
│   │   │   ├── transcripts/page.tsx
│   │   │   ├── compliance/page.tsx
│   │   │   └── settings/page.tsx
│   │   └── api/                       # Next.js API routes (proxy to backend)
│   │
│   ├── components/
│   │   ├── ui/                        # shadcn/ui components
│   │   ├── campaigns/
│   │   ├── analytics/
│   │   └── layout/
│   │
│   ├── lib/
│   │   ├── api.ts                     # API client (axios/fetch wrapper)
│   │   ├── auth.ts                    # Auth utilities
│   │   └── supabase.ts                # Supabase Realtime client
│   │
│   └── stores/                        # Zustand stores
│
├── docker-compose.yml                 # Local development
├── .env.example
└── README.md
```

---

## 4. Database Schema

### 4.1 Core Tables

```sql
-- ORGANISATIONS (tenants)
CREATE TABLE organisations (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    name VARCHAR(255) NOT NULL,
    slug VARCHAR(100) UNIQUE NOT NULL,
    status VARCHAR(50) DEFAULT 'active',  -- active, suspended
    created_at TIMESTAMPTZ DEFAULT NOW(),
    updated_at TIMESTAMPTZ DEFAULT NOW()
);

-- USERS
CREATE TABLE users (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    organisation_id UUID NOT NULL REFERENCES organisations(id) ON DELETE CASCADE,
    email VARCHAR(255) NOT NULL,
    password_hash VARCHAR(255) NOT NULL,
    full_name VARCHAR(255),
    role VARCHAR(50) NOT NULL,  -- admin, campaign_manager, analyst, auditor
    is_active BOOLEAN DEFAULT true,
    last_login TIMESTAMPTZ,
    created_at TIMESTAMPTZ DEFAULT NOW(),
    updated_at TIMESTAMPTZ DEFAULT NOW(),
    UNIQUE(email, organisation_id)
);

-- API KEYS (hashed, scoped per organisation)
CREATE TABLE api_keys (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    organisation_id UUID NOT NULL REFERENCES organisations(id) ON DELETE CASCADE,
    name VARCHAR(255) NOT NULL,
    key_hash VARCHAR(255) NOT NULL UNIQUE,
    key_prefix VARCHAR(10) NOT NULL,  -- first 8 chars for identification
    last_used_at TIMESTAMPTZ,
    created_by UUID REFERENCES users(id),
    created_at TIMESTAMPTZ DEFAULT NOW()
);

-- VOICE CLONES
CREATE TABLE voice_clones (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    organisation_id UUID NOT NULL REFERENCES organisations(id) ON DELETE CASCADE,
    name VARCHAR(255) NOT NULL,
    provider VARCHAR(50) NOT NULL,  -- elevenlabs, cartesia
    provider_voice_id VARCHAR(255) NOT NULL,
    status VARCHAR(50) DEFAULT 'ready',  -- processing, ready, failed
    sample_url VARCHAR(500),  -- URL to original audio in R2 (encrypted)
    created_by UUID REFERENCES users(id),
    created_at TIMESTAMPTZ DEFAULT NOW()
);

-- PHONE NUMBERS
CREATE TABLE phone_numbers (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    organisation_id UUID NOT NULL REFERENCES organisations(id) ON DELETE CASCADE,
    provider VARCHAR(50) NOT NULL,  -- africas_talking, twilio
    phone_number VARCHAR(50) NOT NULL,
    provider_number_id VARCHAR(255),  -- ID in the telephony provider
    country_code VARCHAR(10) DEFAULT 'UG',
    status VARCHAR(50) DEFAULT 'active',
    created_at TIMESTAMPTZ DEFAULT NOW()
);

-- CAMPAIGNS
CREATE TABLE campaigns (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    organisation_id UUID NOT NULL REFERENCES organisations(id) ON DELETE CASCADE,
    name VARCHAR(255) NOT NULL,
    description TEXT,
    type VARCHAR(50) DEFAULT 'outbound',  -- outbound, inbound
    status VARCHAR(50) DEFAULT 'draft',
    -- draft, scheduled, running, paused, completed, cancelled
    
    -- Configuration
    voice_clone_id UUID REFERENCES voice_clones(id),
    phone_number_id UUID REFERENCES phone_numbers(id),
    system_prompt TEXT,  -- The AI agent script/instructions
    
    -- Calling window
    calling_days VARCHAR(100),  -- JSON: ["monday","tuesday",...]
    calling_start_time TIME,    -- e.g. 09:00
    calling_end_time TIME,      -- e.g. 17:00
    timezone VARCHAR(100) DEFAULT 'Africa/Kampala',
    
    -- Concurrency and retry
    max_concurrent_calls INTEGER DEFAULT 10,
    max_retries INTEGER DEFAULT 2,
    retry_delay_hours INTEGER DEFAULT 24,
    
    -- Tracking
    total_contacts INTEGER DEFAULT 0,
    calls_made INTEGER DEFAULT 0,
    calls_answered INTEGER DEFAULT 0,
    calls_unanswered INTEGER DEFAULT 0,
    
    -- Timestamps
    script_approved_at TIMESTAMPTZ,
    script_approved_by UUID REFERENCES users(id),
    launched_at TIMESTAMPTZ,
    completed_at TIMESTAMPTZ,
    created_by UUID REFERENCES users(id),
    created_at TIMESTAMPTZ DEFAULT NOW(),
    updated_at TIMESTAMPTZ DEFAULT NOW()
);

-- CONTACTS (per campaign — loaded from CSV, purged after completion)
CREATE TABLE contacts (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    organisation_id UUID NOT NULL REFERENCES organisations(id) ON DELETE CASCADE,
    campaign_id UUID NOT NULL REFERENCES campaigns(id) ON DELETE CASCADE,
    name VARCHAR(255),
    phone_number VARCHAR(50) NOT NULL,
    status VARCHAR(50) DEFAULT 'pending',
    -- pending, calling, answered, unanswered, completed, opted_out, failed
    attempts INTEGER DEFAULT 0,
    last_attempt_at TIMESTAMPTZ,
    created_at TIMESTAMPTZ DEFAULT NOW()
);

-- CALLS
CREATE TABLE calls (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    organisation_id UUID NOT NULL REFERENCES organisations(id) ON DELETE CASCADE,
    campaign_id UUID REFERENCES campaigns(id),
    contact_id UUID REFERENCES contacts(id),
    
    -- Provider data
    provider VARCHAR(50) NOT NULL,  -- vapi
    provider_call_id VARCHAR(255) UNIQUE,
    
    -- Call details
    type VARCHAR(50) NOT NULL,  -- outbound, inbound
    phone_number VARCHAR(50),
    direction VARCHAR(20),  -- outbound, inbound
    status VARCHAR(50),  -- initiated, ringing, answered, completed, failed, no_answer
    
    -- Outcome
    outcome VARCHAR(100),
    -- interested, not_interested, callback_requested, transferred, opted_out, no_answer, failed
    outcome_confidence FLOAT,
    
    -- Duration
    duration_seconds INTEGER,
    started_at TIMESTAMPTZ,
    ended_at TIMESTAMPTZ,
    
    -- Content
    transcript JSONB,  -- Array of {speaker, text, timestamp}
    summary TEXT,
    recording_url VARCHAR(500),  -- URL in R2 (encrypted)
    recording_duration_seconds INTEGER,
    
    -- Billing
    connected_minutes FLOAT,
    cost_usd FLOAT,
    
    created_at TIMESTAMPTZ DEFAULT NOW()
);

-- SUPPRESSION LIST
CREATE TABLE suppression_list (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    organisation_id UUID NOT NULL REFERENCES organisations(id) ON DELETE CASCADE,
    phone_number VARCHAR(50) NOT NULL,
    reason VARCHAR(100),  -- opted_out, manual, uploaded
    added_at TIMESTAMPTZ DEFAULT NOW(),
    added_by UUID REFERENCES users(id),
    UNIQUE(organisation_id, phone_number)
);

-- AUDIT LOG
CREATE TABLE audit_log (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    organisation_id UUID NOT NULL REFERENCES organisations(id),
    user_id UUID REFERENCES users(id),
    action VARCHAR(255) NOT NULL,
    resource_type VARCHAR(100),
    resource_id UUID,
    details JSONB,
    ip_address INET,
    created_at TIMESTAMPTZ DEFAULT NOW()
);

-- RECORDING ACCESS LOG
CREATE TABLE recording_access_log (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    organisation_id UUID NOT NULL REFERENCES organisations(id),
    call_id UUID NOT NULL REFERENCES calls(id),
    accessed_by UUID NOT NULL REFERENCES users(id),
    accessed_at TIMESTAMPTZ DEFAULT NOW()
);
```

### 4.2 Row Level Security Policies

```sql
-- Enable RLS on all tables
ALTER TABLE users ENABLE ROW LEVEL SECURITY;
ALTER TABLE campaigns ENABLE ROW LEVEL SECURITY;
ALTER TABLE contacts ENABLE ROW LEVEL SECURITY;
ALTER TABLE calls ENABLE ROW LEVEL SECURITY;
ALTER TABLE voice_clones ENABLE ROW LEVEL SECURITY;
ALTER TABLE suppression_list ENABLE ROW LEVEL SECURITY;
ALTER TABLE audit_log ENABLE ROW LEVEL SECURITY;

-- Example RLS policy (repeat pattern for all tables)
CREATE POLICY org_isolation ON campaigns
    USING (organisation_id = current_setting('app.current_org_id')::UUID);

-- Set organisation context on each request in application code:
-- SET app.current_org_id = '<org_uuid>';
```

### 4.3 Indexes

```sql
CREATE INDEX idx_campaigns_org ON campaigns(organisation_id);
CREATE INDEX idx_campaigns_status ON campaigns(status);
CREATE INDEX idx_contacts_campaign ON contacts(campaign_id);
CREATE INDEX idx_contacts_status ON contacts(campaign_id, status);
CREATE INDEX idx_calls_campaign ON calls(campaign_id);
CREATE INDEX idx_calls_org ON calls(organisation_id);
CREATE INDEX idx_calls_outcome ON calls(organisation_id, outcome);
CREATE INDEX idx_calls_created ON calls(created_at DESC);
CREATE INDEX idx_suppression_lookup ON suppression_list(organisation_id, phone_number);
CREATE INDEX idx_audit_org_time ON audit_log(organisation_id, created_at DESC);
```

---

## 5. Backend Services

### 5.1 Authentication Service

**File:** `app/routers/auth.py` + `app/services/auth_service.py`

**Endpoints:**

```
POST /auth/login
POST /auth/logout
POST /auth/refresh
POST /auth/reset-password/request
POST /auth/reset-password/confirm
GET  /auth/me
```

**Implementation details:**

- JWT access tokens: 15-minute expiry
- Refresh tokens: 7-day expiry, stored in httpOnly cookie
- Passwords hashed with bcrypt (rounds=12)
- Failed login attempts tracked; account locked after 5 consecutive failures for 15 minutes
- All auth events written to audit_log
- Token payload includes: `user_id`, `organisation_id`, `role`, `exp`

**Login flow:**
1. Validate email + password against users table
2. Check account is active
3. Generate access_token (JWT, 15 min)
4. Generate refresh_token (UUID, stored in DB, 7 days)
5. Return access_token in response body, refresh_token in httpOnly cookie
6. Write to audit_log

---

### 5.2 Campaign Manager

**File:** `app/routers/campaigns.py` + `app/services/campaign_service.py` + `app/tasks/campaign_tasks.py`

**Endpoints:**

```
GET    /campaigns                    # List all campaigns for org
POST   /campaigns                    # Create new campaign
GET    /campaigns/{id}               # Get campaign detail
PUT    /campaigns/{id}               # Update campaign (draft only)
DELETE /campaigns/{id}               # Delete campaign (draft only)
POST   /campaigns/{id}/launch        # Launch campaign
POST   /campaigns/{id}/pause         # Pause running campaign
POST   /campaigns/{id}/resume        # Resume paused campaign
POST   /campaigns/{id}/cancel        # Cancel campaign
GET    /campaigns/{id}/progress      # Live progress (SSE or polling)
POST   /campaigns/{id}/approve-script  # Approve script before launch
```

**Campaign lifecycle:**

```
draft → scheduled → running → paused → running → completed
                                     → cancelled
```

**Launch sequence (campaign_service.launch_campaign):**
1. Validate campaign is in `draft` status
2. Verify script has been approved
3. Verify contacts CSV has been processed (contacts exist in DB)
4. Verify voice clone is ready
5. Verify phone number is active
6. Set campaign status to `scheduled`
7. Enqueue `start_campaign_task` in Celery

**Celery task: `start_campaign_task`:**
1. Check current concurrency against Vapi account limit
2. Pull pending contacts from DB in batches of `max_concurrent_calls`
3. For each contact: call `voice_adapter.dial(contact, campaign_config)`
4. Track active calls count
5. As calls complete (via webhook), pull next batch from queue
6. When all contacts exhausted: set campaign to `completed`
7. Trigger `cleanup_campaign_task`

**Retry logic:**
- If contact status is `unanswered` and `attempts < max_retries`: schedule retry after `retry_delay_hours`
- If contact has `opted_out`: add to suppression_list, never retry
- If campaign is paused: drain current calls, hold queue

**Calling window enforcement:**
- Before dialling each contact, check current time in campaign timezone
- If outside calling_start_time to calling_end_time, or outside calling_days: hold contact in queue
- Scheduler runs every 5 minutes to resume held contacts when window opens

---

### 5.3 Voice Provider Adapter

**File:** `app/services/voice_adapter/`

**Design pattern:** Abstract base class with provider-specific implementations. All campaign code calls `adapter.dial()` and `adapter.configure_inbound()`. The factory returns the correct adapter based on organisation config.

**Base interface:**

```python
# app/services/voice_adapter/base.py
from abc import ABC, abstractmethod

class VoiceProviderAdapter(ABC):

    @abstractmethod
    async def dial(
        self,
        phone_number: str,
        assistant_config: dict,
        metadata: dict
    ) -> dict:
        """Initiate an outbound call. Returns provider call ID."""
        pass

    @abstractmethod
    async def configure_inbound(
        self,
        phone_number_id: str,
        assistant_config: dict
    ) -> dict:
        """Configure an inbound number with an AI assistant."""
        pass

    @abstractmethod
    async def get_call_status(self, provider_call_id: str) -> dict:
        """Get current status of a call."""
        pass

    @abstractmethod
    def verify_webhook_signature(
        self,
        payload: bytes,
        signature: str
    ) -> bool:
        """Verify incoming webhook is from the provider."""
        pass
```

**Vapi adapter:**

```python
# app/services/voice_adapter/vapi_adapter.py
class VapiAdapter(VoiceProviderAdapter):

    BASE_URL = "https://api.vapi.ai"

    async def dial(self, phone_number, assistant_config, metadata):
        payload = {
            "assistantId": assistant_config["assistant_id"],
            "customer": {
                "number": phone_number,
                "name": metadata.get("name")
            },
            "phoneNumberId": assistant_config["phone_number_id"],
            "metadata": metadata
        }
        response = await self.client.post("/call/phone", json=payload)
        return {"provider_call_id": response["id"]}

    async def configure_inbound(self, phone_number_id, assistant_config):
        # Update phone number in Vapi to point to assistant
        await self.client.patch(
            f"/phone-number/{phone_number_id}",
            json={"assistantId": assistant_config["assistant_id"]}
        )
```

**Concurrency management:**
- Before each dial, check Vapi account concurrency via `GET /call` with status filter
- If at limit: put contact back in queue, wait for webhook to signal a call ended
- Track concurrency locally in Redis for faster checks

---

### 5.4 Voice Clone Manager

**File:** `app/routers/voices.py` + `app/services/voice_clone_service.py`

**Endpoints:**

```
GET    /voices                       # List voice clones for org
POST   /voices/clone                 # Upload audio + create clone
GET    /voices/{id}                  # Get clone details
DELETE /voices/{id}                  # Delete clone
POST   /voices/{id}/test             # Make test call with this voice
```

**Clone creation flow:**
1. Receive audio file upload (MP3 or WAV, min 30 seconds, max 10 minutes)
2. Validate file: format, duration, sample rate
3. Upload original audio to R2 at `orgs/{org_id}/voices/{voice_id}/original.{ext}` (encrypted)
4. Set voice_clone status to `processing`
5. Call provider API to create clone:
   - **ElevenLabs:** `POST /voices/add` with audio file and name
   - **Cartesia:** `POST /voices/clone` with audio file
6. Store returned `provider_voice_id` in DB
7. Set voice_clone status to `ready`

**ElevenLabs integration:**
```python
async def clone_elevenlabs(self, name: str, audio_bytes: bytes) -> str:
    response = await self.el_client.post(
        "/voices/add",
        data={"name": name, "description": "Octech voice clone"},
        files={"files": ("audio.mp3", audio_bytes, "audio/mpeg")}
    )
    return response["voice_id"]
```

**Cartesia integration:**
```python
async def clone_cartesia(self, name: str, audio_bytes: bytes) -> str:
    response = await self.cartesia_client.post(
        "/voices/clone",
        json={"name": name, "enhance": True},
        files={"clip": ("audio.mp3", audio_bytes, "audio/mpeg")}
    )
    return response["id"]
```

---

### 5.5 File and Data Service

**File:** `app/routers/files.py` + `app/services/file_service.py`

**Endpoints:**

```
POST   /campaigns/{id}/upload-contacts   # Upload customer CSV
GET    /campaigns/{id}/contacts/status   # Check processing status
GET    /campaigns/{id}/contacts/count    # Count valid contacts
DELETE /campaigns/{id}/contacts          # Manual purge before completion
```

**CSV processing flow:**
1. Receive CSV file upload
2. Detect encoding (chardet)
3. Parse CSV, identify name and phone number columns (flexible column naming)
4. Validate phone numbers: must be Uganda format (+256XX or 07XX) — normalise to +256
5. Deduplicate within upload
6. Check against organisation suppression_list — exclude matches
7. Bulk insert valid contacts into `contacts` table with `status='pending'`
8. Encrypt and upload original CSV to R2 at `orgs/{org_id}/campaigns/{campaign_id}/contacts.csv.enc`
9. Return summary: total rows, valid, duplicates removed, suppressed, invalid

**Auto-purge:**
```python
# Triggered by Celery cleanup_tasks.py
async def purge_campaign_contacts(campaign_id: str):
    # Delete CSV from R2
    await r2_client.delete_object(
        Bucket=settings.R2_BUCKET,
        Key=f"orgs/{org_id}/campaigns/{campaign_id}/contacts.csv.enc"
    )
    # Delete contact rows from DB (keep call records, just remove raw contact data)
    await db.execute(
        "DELETE FROM contacts WHERE campaign_id = :campaign_id",
        {"campaign_id": campaign_id}
    )
```

**Encryption:**
- AES-256-GCM encryption before upload to R2
- Encryption key derived from organisation_id using PBKDF2 with application master key
- Master key stored in environment variables / Doppler, never in code

---

### 5.6 Webhook Handler

**File:** `app/routers/webhooks.py` + `app/services/webhook_service.py`

**Endpoints:**

```
POST   /webhooks/vapi                # Vapi call lifecycle events
```

**Vapi webhook events handled:**

```python
VAPI_EVENTS = {
    "call.started": handle_call_started,
    "call.ended": handle_call_ended,
    "transcript.update": handle_transcript_update,
    "function-call": handle_function_call,  # For tool-calling (knowledge base queries)
}
```

**call.ended handler:**
```python
async def handle_call_ended(payload: dict, db: AsyncSession):
    provider_call_id = payload["call"]["id"]
    call = await get_call_by_provider_id(provider_call_id, db)

    # Extract outcome from end_reason and messages
    outcome = classify_outcome(payload)

    # Calculate duration and cost
    duration = payload["call"]["endedAt"] - payload["call"]["startedAt"]
    cost = payload["call"].get("cost", 0)

    # Process transcript — redact PII patterns
    transcript = redact_pii(payload.get("transcript", []))

    # Store recording URL if available
    recording_url = payload["call"].get("recordingUrl")
    if recording_url:
        # Download and re-upload to our R2 for control
        await store_recording(recording_url, call.id, call.organisation_id)

    # Update call record
    await update_call(call.id, {
        "status": "completed",
        "outcome": outcome,
        "duration_seconds": duration,
        "transcript": transcript,
        "cost_usd": cost,
        "ended_at": payload["call"]["endedAt"]
    }, db)

    # Update contact status
    await update_contact_status(call.contact_id, outcome, db)

    # Update campaign counters (atomic increment)
    await increment_campaign_counter(call.campaign_id, outcome, db)

    # If opted out: add to suppression list
    if outcome == "opted_out":
        await add_to_suppression(call.organisation_id, call.phone_number, db)

    # Check if campaign is complete
    await check_campaign_completion(call.campaign_id, db)
```

**PII redaction:**
```python
import re

PII_PATTERNS = [
    (r'\b\d{4}[\s-]?\d{4}[\s-]?\d{4}[\s-]?\d{4}\b', '[CARD_REDACTED]'),  # card numbers
    (r'\b\d{4}\b', '[PIN_REDACTED]'),  # 4-digit PINs
    (r'\bpassword[:\s]+\S+', '[PASSWORD_REDACTED]'),
    (r'\bpin[:\s]+\d+', '[PIN_REDACTED]'),
]

def redact_pii(transcript: list) -> list:
    redacted = []
    for turn in transcript:
        text = turn.get("text", "")
        for pattern, replacement in PII_PATTERNS:
            text = re.sub(pattern, replacement, text, flags=re.IGNORECASE)
        redacted.append({**turn, "text": text})
    return redacted
```

---

### 5.7 Analytics Service

**File:** `app/routers/analytics.py` + `app/services/analytics_service.py`

**Endpoints:**

```
GET    /analytics/campaigns/{id}/summary      # Full campaign summary
GET    /analytics/campaigns/{id}/outcomes     # Outcome breakdown
GET    /analytics/campaigns/{id}/timeline     # Calls over time
GET    /analytics/campaigns/{id}/questions    # Common questions from transcripts
GET    /analytics/calls                       # List calls with filters
GET    /analytics/calls/{id}                  # Single call detail
GET    /analytics/calls/{id}/recording        # Signed URL for recording
GET    /analytics/export/csv                  # Export outcomes as CSV
GET    /analytics/export/pdf                  # Export campaign report as PDF
```

**Common questions aggregation:**
- After campaign completion, run a Celery task to scan all transcripts
- Extract customer questions from transcript turns where speaker is "customer"
- Group and count similar questions (simple frequency count on normalised text)
- Store top 20 as JSON in campaign record

**Recording access:**
- Never return raw R2 URL directly
- Generate signed temporary URL (1-hour expiry)
- Log access to `recording_access_log`

---

## 6. Frontend Modules

### 6.1 Authentication Pages

**Files:** `app/(auth)/login/page.tsx`, `app/(auth)/reset-password/`

- Login form: email + password, remember me checkbox
- On success: redirect to dashboard, store access_token in memory (not localStorage), refresh_token in httpOnly cookie
- Password reset: request email → confirm with token → set new password
- Session refresh: TanStack Query background refresh every 10 minutes using refresh_token

### 6.2 Dashboard Home

**File:** `app/(dashboard)/page.tsx`

- Summary cards: active campaigns, calls today, answer rate this week, total cost this month
- Recent campaigns table (last 5)
- Recent calls list (last 10)
- Quick action buttons: New Campaign, View Reports

### 6.3 Campaign List

**File:** `app/(dashboard)/campaigns/page.tsx`

- Table of all campaigns with: name, status badge, contacts count, answer rate, cost, created date
- Filter by status
- Search by name
- Create new campaign button → `/campaigns/new`
- Click row → campaign detail

### 6.4 Campaign Creation

**File:** `app/(dashboard)/campaigns/new/page.tsx`

Multi-step form using React Hook Form + Zod:

**Step 1 — Campaign Details:**
- Campaign name (required)
- Campaign type: Outbound / Inbound
- Description / what this campaign is about
- Upload customer CSV (for outbound only)
  - Show validation results: valid contacts, duplicates, suppressed, invalid
  - Preview first 5 rows

**Step 2 — Script Configuration:**
- Rich textarea for system prompt / campaign script
- Helper text: "Describe what the AI should say, what the campaign is about, what questions to answer, and what outcome to aim for"
- Preview button: shows how the script will be formatted for the AI

**Step 3 — Voice and Number:**
- Select voice clone from dropdown (shows status: ready / processing)
- Select phone number from dropdown
- Option to create new voice clone → opens voice management modal

**Step 4 — Calling Window:**
- Days of week (checkbox grid)
- Start time / End time (time pickers)
- Timezone selector (defaults to Africa/Kampala)
- Max concurrent calls (number input, default 10)
- Retry settings: max retries, retry delay

**Step 5 — Review and Approve:**
- Full summary of all settings
- Script displayed in full for review
- Approve script checkbox (required to proceed)
- Save as Draft / Launch Campaign buttons

### 6.5 Campaign Live View

**File:** `app/(dashboard)/campaigns/[id]/page.tsx`

- Real-time updates via Supabase Realtime subscription on `campaigns` and `calls` tables
- Live metrics row: calls made, answered (green), unanswered (amber), pending, active right now
- Outcome breakdown doughnut chart (Recharts)
- Running cost counter
- Live call feed: scrolling list of recent calls with outcome badge
- Pause / Resume / Cancel buttons (role-gated)
- Link to Results page

### 6.6 Campaign Results

**File:** `app/(dashboard)/campaigns/[id]/results/page.tsx`

- Campaign summary stats
- Outcome breakdown table + chart
- Interested customers table (name, phone, summary, lead score)
- Full call log table: name, phone, outcome, duration, cost, transcript link, recording link
- TanStack Table with sort, filter, search
- Export buttons: CSV, PDF

### 6.7 Transcript Viewer

Modal or page: shows turn-by-turn transcript with timestamps, speaker labels, outcome classification, and recording player (wavesurfer.js).

### 6.8 Voice Management

**File:** `app/(dashboard)/voices/page.tsx`

- List of voice clones: name, provider, status, created date
- Create new voice clone:
  - Upload audio file (drag and drop)
  - Select provider (ElevenLabs / Cartesia)
  - Name the voice
  - Progress indicator during cloning
- Delete voice clone (confirmation dialog)
- Test voice clone: enter a sentence, generate a preview

### 6.9 Compliance and Audit

**File:** `app/(dashboard)/compliance/page.tsx`

- Suppression list: view, add manually, upload CSV of numbers to suppress
- Opt-out registry: all customers who opted out, with date and campaign
- Audit log table: all actions with user, timestamp, action type
- Recording access log: who accessed which recordings
- Data retention settings: configure retention period per data type

### 6.10 Organisation Settings

**File:** `app/(dashboard)/settings/page.tsx`

- Organisation details: name, timezone
- User management: list users, invite new user (sends email), edit role, deactivate
- API keys: list (prefix only), create new, revoke
- Phone numbers: list, add new (triggers Africa's Talking provisioning)
- Billing: usage summary (minutes this month, cost breakdown)

---

## 7. External Provider Integrations

### 7.1 Vapi

**Base URL:** `https://api.vapi.ai`  
**Auth:** `Authorization: Bearer {VAPI_API_KEY}`  
**SDK:** Use httpx async client directly (no official Python SDK as of 2025)

**Key API calls used:**

```python
# Create outbound call
POST /call/phone
{
    "assistantId": "...",
    "customer": {"number": "+256...", "name": "John"},
    "phoneNumberId": "...",
    "metadata": {"contact_id": "...", "campaign_id": "..."}
}

# Import phone number (SIP trunk from Africa's Talking)
POST /phone-number
{
    "provider": "byo-sip-trunk",
    "sipTrunkCredentialId": "...",
    "number": "+256312XXXXXX",
    "name": "HFB Uganda Number"
}

# Configure inbound assistant on number
PATCH /phone-number/{id}
{"assistantId": "..."}

# Check concurrency
GET /call?status=in-progress&limit=1
# Returns count in x-total-count header
```

**Webhook events received at `POST /webhooks/vapi`:**
```json
{
    "type": "call.ended",
    "call": {
        "id": "...",
        "endedAt": "...",
        "duration": 127,
        "cost": 0.17,
        "transcript": [...],
        "recordingUrl": "...",
        "metadata": {"contact_id": "...", "campaign_id": "..."},
        "endedReason": "customer-ended-call"
    }
}
```

**Concurrency management:**
- Default Vapi account: 10 concurrent call slots
- To increase: request via Vapi dashboard or API
- Track in Redis: `INCR octech:concurrency:{vapi_account_id}` on call start, `DECR` on call end
- Before each dial: check Redis counter < limit

### 7.2 ElevenLabs

**Base URL:** `https://api.elevenlabs.io/v1`  
**Auth:** `xi-api-key: {ELEVENLABS_API_KEY}`

```python
# Create voice clone
POST /voices/add
FormData:
  name: "HFB Uganda Voice"
  files: [audio_file]

# Generate speech (TTS) — used for test preview only
# Actual TTS during calls is handled by Vapi integration
POST /text-to-speech/{voice_id}
{
    "text": "Hello, this is a test",
    "voice_settings": {"stability": 0.5, "similarity_boost": 0.8}
}
```

### 7.3 Cartesia

**Base URL:** `https://api.cartesia.ai`  
**Auth:** `X-API-Key: {CARTESIA_API_KEY}`

```python
# Clone voice
POST /voices/clone
{
    "name": "HFB Uganda Voice",
    "enhance": true
}
# + multipart audio file

# TTS for preview
POST /tts/bytes
{
    "model_id": "sonic-english",
    "voice": {"mode": "id", "id": "{voice_id}"},
    "transcript": "Hello, this is a test"
}
```

### 7.4 Africa's Talking

**Base URL:** `https://voice.africastalking.com`  
**Auth:** `ApiKey: {AT_API_KEY}` + `Username: {AT_USERNAME}`

**Number provisioning:** Done manually through AT dashboard. The number is then imported into Vapi as a SIP trunk.

**SIP trunk setup:**
1. In AT dashboard: create SIP credentials for the number
2. In Vapi: `POST /credential` with SIP credentials
3. In Vapi: `POST /phone-number` with `provider: "byo-sip-trunk"`

**Inbound routing:**
- AT routes inbound calls to Vapi via SIP
- No direct API call needed once SIP is configured

**Cost tracking:**
- AT provides call detail records via webhook or API
- Poll `GET /calls` for cost reconciliation

### 7.5 Cloudflare R2

**SDK:** `boto3` (S3-compatible API)

```python
import boto3

r2 = boto3.client(
    "s3",
    endpoint_url=f"https://{ACCOUNT_ID}.r2.cloudflarestorage.com",
    aws_access_key_id=R2_ACCESS_KEY,
    aws_secret_access_key=R2_SECRET_KEY,
    region_name="auto"
)

# Upload encrypted file
r2.put_object(
    Bucket="octech-files",
    Key=f"orgs/{org_id}/campaigns/{campaign_id}/contacts.csv.enc",
    Body=encrypted_bytes,
    ServerSideEncryption="AES256"
)

# Generate signed URL for recording access (1 hour)
url = r2.generate_presigned_url(
    "get_object",
    Params={"Bucket": "octech-files", "Key": key},
    ExpiresIn=3600
)

# Lifecycle rule: auto-delete CSV files after 72 hours
# Configure in R2 dashboard with prefix: orgs/*/campaigns/*/contacts.csv.enc
```

---

## 8. Security Implementation

### 8.1 Authentication and Authorisation

```python
# JWT token verification dependency
async def get_current_user(
    token: str = Depends(oauth2_scheme),
    db: AsyncSession = Depends(get_db)
) -> User:
    payload = verify_jwt(token)
    user = await get_user(payload["user_id"], db)
    if not user or not user.is_active:
        raise HTTPException(401)
    # Set RLS context
    await db.execute(
        f"SET app.current_org_id = '{user.organisation_id}'"
    )
    return user

# Role checking dependency
def require_role(*roles: str):
    async def checker(user: User = Depends(get_current_user)):
        if user.role not in roles:
            raise HTTPException(403, "Insufficient permissions")
        return user
    return checker

# Usage in routes
@router.post("/campaigns/{id}/launch")
async def launch_campaign(
    id: UUID,
    user: User = Depends(require_role("admin", "campaign_manager"))
):
    ...
```

### 8.2 Input Sanitisation

```python
# On API Gateway — strip dangerous patterns before any processing
INJECTION_PATTERNS = [
    r"<script[^>]*>",
    r"javascript:",
    r"data:text/html",
    r"\bUNION\b.*\bSELECT\b",  # SQL injection
    r"\bDROP\b.*\bTABLE\b",
]

def sanitise_input(text: str) -> str:
    for pattern in INJECTION_PATTERNS:
        if re.search(pattern, text, re.IGNORECASE):
            raise HTTPException(400, "Invalid input")
    return text.strip()
```

### 8.3 Rate Limiting

```python
# Using slowapi (FastAPI rate limiter)
from slowapi import Limiter
from slowapi.util import get_remote_address

limiter = Limiter(key_func=get_remote_address)

@router.post("/auth/login")
@limiter.limit("5/minute")
async def login(...):
    ...

@router.post("/campaigns/{id}/upload-contacts")
@limiter.limit("10/hour")
async def upload_contacts(...):
    ...
```

### 8.4 File Encryption

```python
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
import os

def encrypt_file(data: bytes, org_id: str) -> bytes:
    key = derive_key(org_id, settings.MASTER_ENCRYPTION_KEY)
    nonce = os.urandom(12)
    aesgcm = AESGCM(key)
    ciphertext = aesgcm.encrypt(nonce, data, None)
    return nonce + ciphertext  # prepend nonce for decryption

def decrypt_file(data: bytes, org_id: str) -> bytes:
    key = derive_key(org_id, settings.MASTER_ENCRYPTION_KEY)
    nonce, ciphertext = data[:12], data[12:]
    aesgcm = AESGCM(key)
    return aesgcm.decrypt(nonce, ciphertext, None)
```

---

## 9. Environment Variables

```bash
# Application
APP_ENV=development  # development, staging, production
SECRET_KEY=          # 64-char random string for JWT signing
MASTER_ENCRYPTION_KEY=  # 32-byte key for AES-256 file encryption

# Database
DATABASE_URL=postgresql+asyncpg://user:pass@host:5432/octech
SUPABASE_URL=
SUPABASE_ANON_KEY=
SUPABASE_SERVICE_ROLE_KEY=

# Redis
REDIS_URL=redis://localhost:6379/0

# Voice AI Provider
VAPI_API_KEY=
VAPI_WEBHOOK_SECRET=  # For webhook signature verification

# Voice Cloning
ELEVENLABS_API_KEY=
CARTESIA_API_KEY=

# Telephony
AT_API_KEY=           # Africa's Talking API key
AT_USERNAME=          # Africa's Talking username

# File Storage
R2_ACCOUNT_ID=
R2_ACCESS_KEY=
R2_SECRET_KEY=
R2_BUCKET=octech-files

# Email
RESEND_API_KEY=
FROM_EMAIL=noreply@octech.ai

# Monitoring
SENTRY_DSN=

# Frontend
NEXT_PUBLIC_API_URL=https://api.octech.ai
NEXT_PUBLIC_SUPABASE_URL=
NEXT_PUBLIC_SUPABASE_ANON_KEY=
```

---

## 10. API Reference

### 10.1 Authentication Headers

All authenticated endpoints require:
```
Authorization: Bearer {access_token}
```

Or for API key access:
```
X-API-Key: {api_key}
```

### 10.2 Standard Response Format

```json
{
    "data": {},
    "meta": {
        "page": 1,
        "per_page": 20,
        "total": 150
    }
}
```

### 10.3 Error Format

```json
{
    "error": {
        "code": "CAMPAIGN_NOT_FOUND",
        "message": "Campaign with ID xyz was not found",
        "field": null
    }
}
```

### 10.4 Pagination

All list endpoints accept:
- `?page=1&per_page=20`
- `?sort_by=created_at&sort_dir=desc`
- Endpoint-specific filters documented inline

---

## 11. Testing Requirements

### 11.1 Backend Tests

```
tests/
├── unit/
│   ├── test_auth_service.py
│   ├── test_campaign_service.py
│   ├── test_voice_adapter.py
│   ├── test_file_service.py
│   ├── test_webhook_service.py
│   └── test_pii_redaction.py
├── integration/
│   ├── test_campaign_lifecycle.py     # Full campaign: create → launch → complete
│   ├── test_csv_processing.py         # Upload → validate → purge
│   ├── test_webhook_handling.py       # Simulate Vapi webhook events
│   └── test_rls_isolation.py          # Verify org A cannot access org B data
└── load/
    └── test_concurrent_calls.py       # Simulate 50 concurrent webhook events
```

**Critical test: RLS isolation**
```python
async def test_org_isolation():
    org_a = await create_test_org()
    org_b = await create_test_org()
    campaign_a = await create_campaign(org_a.id)

    # Attempt to access org A's campaign as org B
    async with set_rls_context(org_b.id):
        result = await db.execute(
            "SELECT * FROM campaigns WHERE id = :id",
            {"id": campaign_a.id}
        )
        assert result.rowcount == 0  # Must return nothing
```

### 11.2 Frontend Tests

- Unit tests with Vitest for utility functions
- Component tests with React Testing Library for forms and tables
- E2E tests with Playwright for critical flows:
  - Login → create campaign → upload CSV → approve script → launch
  - View live dashboard → see outcome update
  - Download results CSV

---

## 12. Deployment Configuration

### 12.1 Docker

```dockerfile
# backend/Dockerfile
FROM python:3.11-slim

WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

COPY app/ ./app/
COPY migrations/ ./migrations/

CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000"]
```

### 12.2 Railway Configuration

```toml
# railway.toml
[build]
builder = "dockerfile"
dockerfilePath = "./backend/Dockerfile"

[deploy]
startCommand = "uvicorn app.main:app --host 0.0.0.0 --port $PORT"
healthcheckPath = "/health"
restartPolicyType = "on_failure"
```

### 12.3 Database Migrations

```bash
# Run migrations on deploy
alembic upgrade head

# Create new migration
alembic revision --autogenerate -m "add_recording_access_log"
```

### 12.4 Health Check Endpoint

```python
@app.get("/health")
async def health():
    return {
        "status": "healthy",
        "db": await check_db_connection(),
        "redis": await check_redis_connection(),
        "version": settings.APP_VERSION
    }
```

---

## Appendix: Phase Build Order

Build in this exact sequence to ensure each phase is testable:

### Phase 1 (Month 1) — Foundation
1. Database schema + migrations
2. RLS policies
3. Auth service (login, JWT, refresh)
4. API Gateway skeleton
5. CI/CD pipeline

### Phase 2 (Month 2) — Campaign Engine
1. Campaign CRUD
2. Contact model + CSV upload
3. Voice Provider Adapter (Vapi)
4. Celery + Redis queue setup
5. Webhook handler (basic)
6. End-to-end test call

### Phase 3 (Month 3) — Voice and Analytics
1. Voice Clone Manager (ElevenLabs + Cartesia)
2. Analytics service
3. Webhook handler (full — transcripts, recordings, PII)
4. Inbound configuration

### Phase 4 (Month 4) — Frontend Core
1. Auth pages
2. Campaign creation wizard
3. Campaign list and status
4. Live dashboard with Realtime

### Phase 5 (Month 5) — Full Dashboard
1. Results and transcript viewer
2. Recording playback
3. Voice management UI
4. Compliance dashboard
5. Settings and user management

### Phase 6 (Month 6) — Security and Launch
1. Rate limiting
2. Full input sanitisation audit
3. Penetration test prep
4. Load testing (concurrent calls)
5. Production deployment
6. Monitoring setup
