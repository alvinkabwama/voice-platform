-- migrate_suppression.sql
-- Creates the suppression_list table and adds any indexes.
-- Run this once against the production database after deploying the code changes.
-- Safe to re-run — all statements use IF NOT EXISTS guards.

-- The suppression list stores phone numbers that must never be called again
-- for a given organisation. Numbers are added manually, via CSV upload, or
-- automatically when a contact says the opt-out phrase during a call.
CREATE TABLE IF NOT EXISTS suppression_list (
    id               UUID         NOT NULL DEFAULT gen_random_uuid(),
    organisation_id  UUID         NOT NULL REFERENCES organisations(id),
    phone_number     VARCHAR(50)  NOT NULL,
    reason           VARCHAR(100) NOT NULL DEFAULT 'manual',
    added_at         TIMESTAMPTZ  NOT NULL DEFAULT NOW(),
    added_by_user_id UUID         REFERENCES users(id),

    CONSTRAINT pk_suppression_list PRIMARY KEY (id),
    -- One entry per phone number per organisation — prevents double-suppression
    CONSTRAINT uq_suppression_org_phone UNIQUE (organisation_id, phone_number)
);

-- Fast look-up when the webhook fires and we need to check if a number should be suppressed
CREATE INDEX IF NOT EXISTS idx_suppression_list_org_phone
    ON suppression_list (organisation_id, phone_number);
