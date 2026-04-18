-- migrate_inbound.sql
-- ─────────────────────────────────────────────────────────────────────────────
-- Run this once against the production/dev database to add inbound call support.
-- Safe to run multiple times — all statements use IF NOT EXISTS / IF EXISTS guards.
--
-- Run with:
--   psql $DATABASE_URL -f scripts/migrate_inbound.sql
-- ─────────────────────────────────────────────────────────────────────────────

-- 1. Create the inbound_agents table.
--    One row per organisation — the always-on receptionist agent.
CREATE TABLE IF NOT EXISTS inbound_agents (
    id                   UUID        PRIMARY KEY DEFAULT gen_random_uuid(),
    organisation_id      UUID        NOT NULL REFERENCES organisations(id),
    name                 VARCHAR(255) NOT NULL DEFAULT 'Inbound Agent',
    vapi_assistant_id    VARCHAR(255),
    vapi_phone_number_id VARCHAR(255),
    is_active            BOOLEAN     NOT NULL DEFAULT FALSE,
    settings             JSONB       NOT NULL DEFAULT '{}',
    created_at           TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

-- 2. Add call direction — 'outbound' (default) or 'inbound'.
--    Existing rows default to 'outbound' automatically.
ALTER TABLE calls
    ADD COLUMN IF NOT EXISTS direction VARCHAR(20) NOT NULL DEFAULT 'outbound';

-- 3. Make campaign_id nullable — inbound calls don't belong to a campaign.
ALTER TABLE calls
    ALTER COLUMN campaign_id DROP NOT NULL;

-- 4. Add inbound_agent_id FK to calls — set for inbound calls, null for outbound.
ALTER TABLE calls
    ADD COLUMN IF NOT EXISTS inbound_agent_id UUID REFERENCES inbound_agents(id);
