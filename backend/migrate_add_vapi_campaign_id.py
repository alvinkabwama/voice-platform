# migrate_add_vapi_campaign_id.py
# ─────────────────────────────────────────────────────────────────────────────
# Adds vapi_campaign_id column to the campaigns table.
#
# This column stores the Vapi campaign ID created when a campaign is launched
# via Vapi's campaign API. It is used to end the Vapi campaign when an operator
# pauses or cancels an outbound campaign.
#
# Run once:
#   python migrate_add_vapi_campaign_id.py
#
# Safe to run multiple times — skips if the column already exists.
# ─────────────────────────────────────────────────────────────────────────────

import asyncio
import logging
from sqlalchemy import text
from app.database import engine

logging.basicConfig(level=logging.INFO)
log = logging.getLogger("migrate")


async def run():
    async with engine.begin() as conn:
        # Check whether the column already exists before adding it
        result = await conn.execute(text("""
            SELECT column_name
            FROM information_schema.columns
            WHERE table_name = 'campaigns'
              AND column_name = 'vapi_campaign_id'
        """))
        if result.fetchone():
            log.info("Column 'vapi_campaign_id' already exists — skipping migration.")
            return

        await conn.execute(text("""
            ALTER TABLE campaigns
            ADD COLUMN vapi_campaign_id VARCHAR(255)
        """))
        log.info("Added column 'vapi_campaign_id' to campaigns table.")


if __name__ == "__main__":
    asyncio.run(run())
