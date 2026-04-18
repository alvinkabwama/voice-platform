# migrate_add_contacts.py
# ─────────────────────────────────────────────────────────────────────────────
# Creates the contacts table and adds vapi_phone_number_id to campaigns.
#
# Usage (from the backend directory, with venv active):
#   python migrate_add_contacts.py
# ─────────────────────────────────────────────────────────────────────────────

import asyncio, os, sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from dotenv import load_dotenv
load_dotenv(os.path.join(os.path.dirname(os.path.abspath(__file__)), ".env"))
import asyncpg


async def run():
    conn_url = os.environ["DATABASE_URL"].replace("postgresql+asyncpg://", "postgresql://")
    print("Connecting to database...")
    conn = await asyncpg.connect(conn_url)

    try:
        # contacts table
        await conn.execute("""
            CREATE TABLE IF NOT EXISTS contacts (
                id                UUID PRIMARY KEY DEFAULT gen_random_uuid(),
                organisation_id   UUID NOT NULL REFERENCES organisations(id),
                campaign_id       UUID NOT NULL REFERENCES campaigns(id),
                name              VARCHAR(255),
                phone_number      VARCHAR(50) NOT NULL,
                status            VARCHAR(50) NOT NULL DEFAULT 'pending',
                skip_reason       VARCHAR(255),
                vapi_call_id      VARCHAR(255),
                created_at        TIMESTAMPTZ NOT NULL DEFAULT now()
            );
        """)
        print("OK  contacts table created")

        # Index for fast lookups by campaign + status (used by launch endpoint)
        await conn.execute("""
            CREATE INDEX IF NOT EXISTS idx_contacts_campaign_status
            ON contacts (campaign_id, status);
        """)
        print("OK  idx_contacts_campaign_status index created")

        # vapi_phone_number_id on campaigns
        await conn.execute("""
            ALTER TABLE campaigns
            ADD COLUMN IF NOT EXISTS vapi_phone_number_id VARCHAR(255);
        """)
        print("OK  vapi_phone_number_id column added to campaigns")

    finally:
        await conn.close()

    print()
    print("Migration complete.")


if __name__ == "__main__":
    asyncio.run(run())
