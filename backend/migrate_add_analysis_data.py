# migrate_add_analysis_data.py
# ─────────────────────────────────────────────────────────────────────────────
# Adds the analysis_data JSONB column to the calls table.
#
# This column stores the full structured analytics blob extracted by Vapi's
# analysis plan — all 40+ fields (call_summary, appointment_booked, csat,
# lead_qualified, etc.) — for every call. The most-queried fields (outcome,
# sentiment, lead_score) remain in their own indexed columns; everything else
# lives in analysis_data so no data is ever discarded.
#
# Usage (from the backend directory, with venv active):
#   python migrate_add_analysis_data.py
# ─────────────────────────────────────────────────────────────────────────────

import asyncio
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from dotenv import load_dotenv
load_dotenv(os.path.join(os.path.dirname(os.path.abspath(__file__)), ".env"))

import asyncpg


async def run():
    db_url = os.environ.get("DATABASE_URL", "")

    # asyncpg uses postgresql:// not postgresql+asyncpg://
    conn_url = db_url.replace("postgresql+asyncpg://", "postgresql://")

    print("Connecting to database...")
    conn = await asyncpg.connect(conn_url)

    try:
        # Add analysis_data column if it does not already exist
        await conn.execute("""
            ALTER TABLE calls
            ADD COLUMN IF NOT EXISTS analysis_data JSONB;
        """)
        print("OK  analysis_data JSONB column added to calls table")

    finally:
        await conn.close()

    print()
    print("Migration complete.")


if __name__ == "__main__":
    asyncio.run(run())
