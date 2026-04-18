"""
migrate_add_audit_log.py
─────────────────────────────────────────────────────────────────────────────
Creates the audit_log table. Idempotent — safe to run multiple times.

Run from the backend/ directory:
    python migrate_add_audit_log.py
"""

import asyncio
import logging
from sqlalchemy import text
from app.database import engine

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
log = logging.getLogger(__name__)

CREATE_TABLE = """
CREATE TABLE IF NOT EXISTS audit_log (
    id               UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    organisation_id  UUID NOT NULL REFERENCES organisations(id),
    user_id          UUID REFERENCES users(id) ON DELETE SET NULL,
    action           VARCHAR(100) NOT NULL,
    entity_type      VARCHAR(50),
    entity_id        VARCHAR(255),
    entity_name      VARCHAR(255),
    details          JSONB,
    created_at       TIMESTAMPTZ NOT NULL DEFAULT NOW()
);
"""

CREATE_INDEX_ORG = """
CREATE INDEX IF NOT EXISTS ix_audit_log_organisation_id
    ON audit_log (organisation_id, created_at DESC);
"""

CREATE_INDEX_ACTION = """
CREATE INDEX IF NOT EXISTS ix_audit_log_action
    ON audit_log (action);
"""


async def run():
    async with engine.begin() as conn:
        await conn.execute(text(CREATE_TABLE))
        log.info("Table 'audit_log' created (or already exists)")

        await conn.execute(text(CREATE_INDEX_ORG))
        log.info("Index ix_audit_log_organisation_id created (or already exists)")

        await conn.execute(text(CREATE_INDEX_ACTION))
        log.info("Index ix_audit_log_action created (or already exists)")

    log.info("Migration complete.")


if __name__ == "__main__":
    asyncio.run(run())
