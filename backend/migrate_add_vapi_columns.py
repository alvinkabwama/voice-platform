# migrate_add_vapi_columns.py
# ─────────────────────────────────────────────────────────────────────────────
# One-time migration script — adds the two new Vapi columns to the database.
#
# Run this ONCE against your development and production databases after pulling
# this change. It is safe to run multiple times — it checks if the column
# already exists before adding it.
#
# Usage:
#   cd backend
#   source venv/Scripts/activate        # Windows
#   source venv/bin/activate            # Mac/Linux
#   python migrate_add_vapi_columns.py
#
# What it adds:
#   campaigns.vapi_assistant_id  — links a campaign to its Vapi assistant
#   calls.vapi_call_id           — stores the Vapi call ID for idempotency checks
# ─────────────────────────────────────────────────────────────────────────────

import psycopg2
import os
from dotenv import load_dotenv

# Load DATABASE_URL from the .env file in the backend directory
load_dotenv(os.path.join(os.path.dirname(__file__), ".env"))

# Convert asyncpg URL to psycopg2 URL (replace the driver prefix)
db_url = os.environ["DATABASE_URL"].replace("postgresql+asyncpg://", "postgresql://")

print(f"Connecting to: {db_url.split('@')[-1]}")  # Log host only, not credentials

conn = psycopg2.connect(db_url)
conn.autocommit = True
cur = conn.cursor()

migrations = [
    # Add vapi_assistant_id to campaigns — stores the Vapi assistant linked to this campaign
    """
    ALTER TABLE campaigns
    ADD COLUMN IF NOT EXISTS vapi_assistant_id VARCHAR(255);
    """,
    # Add vapi_call_id to calls — unique Vapi call ID used to prevent duplicate webhook inserts
    """
    ALTER TABLE calls
    ADD COLUMN IF NOT EXISTS vapi_call_id VARCHAR(255) UNIQUE;
    """,
]

for sql in migrations:
    print(f"Running: {sql.strip()[:80]}...")
    cur.execute(sql)
    print("  OK")

cur.close()
conn.close()
print("\nMigration complete.")
