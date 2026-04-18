"""
scripts/diagnose_launch.py
──────────────────────────────────────────────────────────────────────────────
Diagnoses why a campaign launch is not placing calls.

Checks (in order):
  1. Database — lists campaigns and their contacts by status
  2. Vapi API key — confirms the key is valid
  3. Vapi assistant — confirms the assistant linked to the campaign exists
  4. Vapi phone number — confirms the phone number ID exists and is active
  5. Test call — fires ONE real call to the first pending contact and prints
                  the Vapi response in full

Run from the backend directory:
    python scripts/diagnose_launch.py

Optionally pass a campaign ID to scope the check:
    python scripts/diagnose_launch.py <campaign-id>
──────────────────────────────────────────────────────────────────────────────
"""

import asyncio
import sys
import os

# Add the backend directory to the path so we can import app modules
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import httpx
from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import create_async_engine, AsyncSession
from sqlalchemy.orm import sessionmaker

from app.config import settings
from app.models import Campaign, Contact, Organisation

# ── Helpers ───────────────────────────────────────────────────────────────────

def ok(msg):   print(f"  [OK]  {msg}")
def fail(msg): print(f"  [FAIL] {msg}")
def info(msg): print(f"  [--]  {msg}")
def head(msg): print(f"\n{'='*60}\n  {msg}\n{'='*60}")


# ─────────────────────────────────────────────────────────────────────────────
# CHECK 1 — Database: list campaigns and contact statuses
# ─────────────────────────────────────────────────────────────────────────────

async def check_database(db: AsyncSession, target_campaign_id: str | None):
    head("CHECK 1 — Database: campaigns and contacts")

    # List all campaigns
    result = await db.execute(
        select(Campaign, Organisation.name.label("org_name"))
        .join(Organisation, Campaign.organisation_id == Organisation.id)
        .where(Campaign.status != "archived")
    )
    rows = result.all()

    if not rows:
        fail("No campaigns found in database")
        return None

    print(f"\n  Found {len(rows)} campaign(s):\n")
    target = None
    for campaign, org_name in rows:
        marker = " <-- TARGET" if target_campaign_id and str(campaign.id) == target_campaign_id else ""
        print(f"    [{campaign.status.upper():10}]  {campaign.name}")
        print(f"               org={org_name}")
        print(f"               id={campaign.id}{marker}")
        print(f"               vapi_assistant_id={campaign.vapi_assistant_id or 'NOT SET'}")

        # Count contacts by status
        contacts_result = await db.execute(
            select(Contact.status, )
            .where(Contact.campaign_id == campaign.id)
        )
        statuses = [r[0] for r in contacts_result.all()]
        counts = {}
        for s in statuses:
            counts[s] = counts.get(s, 0) + 1
        if counts:
            print(f"               contacts={counts}")
        else:
            print(f"               contacts=NONE")
        print()

        # Pick the target campaign
        if target_campaign_id:
            if str(campaign.id) == target_campaign_id:
                target = campaign
        else:
            # Default to the first non-draft, non-archived campaign with contacts
            if not target and counts:
                target = campaign

    if not target:
        if target_campaign_id:
            fail(f"Campaign {target_campaign_id} not found")
        else:
            fail("Could not auto-select a campaign — pass a campaign ID as argument")
        return None

    ok(f"Using campaign: '{target.name}' ({target.id})")
    return target


# ─────────────────────────────────────────────────────────────────────────────
# CHECK 2 — Vapi API key
# ─────────────────────────────────────────────────────────────────────────────

async def check_api_key():
    head("CHECK 2 — Vapi API key")

    key = settings.VAPI_API_KEY
    if not key:
        fail("VAPI_API_KEY is empty — check your .env file")
        return False

    info(f"Key loaded: {key[:8]}...{key[-4:]}")

    # Hit the assistants list endpoint as a lightweight auth probe
    async with httpx.AsyncClient() as client:
        try:
            r = await client.get(
                "https://api.vapi.ai/assistant",
                headers={"Authorization": f"Bearer {key}"},
                timeout=10,
            )
            if r.status_code == 200:
                assistants = r.json()
                ok(f"API key valid — {len(assistants)} assistant(s) on account")
                return True
            elif r.status_code == 401:
                fail(f"API key rejected (401) — key may be wrong or expired")
                info(f"Response: {r.text[:300]}")
                return False
            else:
                fail(f"Unexpected status {r.status_code}")
                info(f"Response: {r.text[:300]}")
                return False
        except Exception as e:
            fail(f"Network error reaching Vapi API: {e}")
            return False


# ─────────────────────────────────────────────────────────────────────────────
# CHECK 3 — Vapi assistant
# ─────────────────────────────────────────────────────────────────────────────

async def check_assistant(campaign: Campaign):
    head("CHECK 3 — Vapi assistant")

    if not campaign.vapi_assistant_id:
        fail("Campaign has no vapi_assistant_id — Push to Vapi first")
        return False

    info(f"Assistant ID: {campaign.vapi_assistant_id}")

    async with httpx.AsyncClient() as client:
        try:
            r = await client.get(
                f"https://api.vapi.ai/assistant/{campaign.vapi_assistant_id}",
                headers={"Authorization": f"Bearer {settings.VAPI_API_KEY}"},
                timeout=10,
            )
            if r.status_code == 200:
                data = r.json()
                ok(f"Assistant exists: name='{data.get('name')}' id={data.get('id')}")
                info(f"Model: {data.get('model', {}).get('model', 'unknown')}")
                info(f"Voice provider: {data.get('voice', {}).get('provider', 'unknown')}")
                return True
            elif r.status_code == 404:
                fail(f"Assistant {campaign.vapi_assistant_id} not found on Vapi — it may have been deleted")
                fail("Fix: clear the vapi_assistant_id from the campaign and push again")
                return False
            else:
                fail(f"Unexpected status {r.status_code}: {r.text[:200]}")
                return False
        except Exception as e:
            fail(f"Network error: {e}")
            return False


# ─────────────────────────────────────────────────────────────────────────────
# CHECK 4 — Vapi phone number
# ─────────────────────────────────────────────────────────────────────────────

POC_PHONE_NUMBER_ID = "cc984b85-4a92-40e2-af8e-e394e75cdcfc"

async def check_phone_number():
    head("CHECK 4 — Vapi phone number")

    info(f"Phone number ID: {POC_PHONE_NUMBER_ID}")

    async with httpx.AsyncClient() as client:
        try:
            r = await client.get(
                "https://api.vapi.ai/phone-number",
                headers={"Authorization": f"Bearer {settings.VAPI_API_KEY}"},
                timeout=10,
            )
            if r.status_code != 200:
                fail(f"Could not list phone numbers: {r.status_code} {r.text[:200]}")
                return False

            numbers = r.json()
            info(f"Phone numbers on account: {len(numbers)}")
            found = None
            for n in numbers:
                number_str = n.get('number') or n.get('sipUri', 'unknown')
                print(f"    id={n.get('id')}  number={number_str}  provider={n.get('provider','?')}")
                if n.get("id") == POC_PHONE_NUMBER_ID:
                    found = n

            if found:
                ok(f"POC phone number found: {found.get('number') or found.get('sipUri')}")
                return True
            else:
                fail(f"POC phone number {POC_PHONE_NUMBER_ID} NOT found on this account")
                fail("The phone number ID in contacts.py is wrong for this Vapi account")
                if numbers:
                    info(f"Suggestion: use id={numbers[0].get('id')} instead")
                return False
        except Exception as e:
            fail(f"Network error: {e}")
            return False


# ─────────────────────────────────────────────────────────────────────────────
# CHECK 5 — Pending contacts
# ─────────────────────────────────────────────────────────────────────────────

async def check_pending_contacts(db: AsyncSession, campaign: Campaign):
    head("CHECK 5 — Pending contacts")

    result = await db.execute(
        select(Contact)
        .where(Contact.campaign_id == campaign.id)
        .order_by(Contact.status, Contact.created_at)
    )
    all_contacts = result.scalars().all()

    pending = [c for c in all_contacts if c.status == "pending"]
    dialling = [c for c in all_contacts if c.status == "dialling"]
    other = [c for c in all_contacts if c.status not in ("pending", "dialling")]

    info(f"Total contacts: {len(all_contacts)}")
    info(f"Pending (will be called on next launch): {len(pending)}")
    info(f"Dialling (stuck — need reset): {len(dialling)}")
    info(f"Other (called/failed/skipped): {len(other)}")

    if dialling:
        print(f"\n  Stuck 'dialling' contacts:")
        for c in dialling:
            print(f"    {c.name or 'unnamed'}  {c.phone_number}  vapi_call_id={c.vapi_call_id}")
        fail(f"{len(dialling)} contact(s) stuck in 'dialling' — run Reset Contacts on the admin panel first")

    if not pending:
        fail("No pending contacts — nothing to launch")
        return []

    ok(f"{len(pending)} pending contact(s) ready to call:")
    for c in pending:
        print(f"    {c.name or 'unnamed'}  {c.phone_number}")
    return pending


# ─────────────────────────────────────────────────────────────────────────────
# CHECK 6 — Fire one test call directly and print the raw Vapi response
# ─────────────────────────────────────────────────────────────────────────────

async def fire_test_call(campaign: Campaign, contact: Contact):
    head("CHECK 6 — Fire one test call via Vapi API")

    info(f"Calling: {contact.name or 'unnamed'}  {contact.phone_number}")
    info(f"Assistant: {campaign.vapi_assistant_id}")
    info(f"Phone number ID: {POC_PHONE_NUMBER_ID}")

    payload = {
        "assistantId": campaign.vapi_assistant_id,
        "phoneNumberId": POC_PHONE_NUMBER_ID,
        "customer": {
            "number": contact.phone_number,
            "name": contact.name or "",
        },
        "assistantOverrides": {
            "metadata": {
                "platform_campaign_id": str(campaign.id),
            }
        },
    }

    info(f"Request payload: {payload}")

    async with httpx.AsyncClient() as client:
        try:
            r = await client.post(
                "https://api.vapi.ai/call",
                headers={
                    "Authorization": f"Bearer {settings.VAPI_API_KEY}",
                    "Content-Type": "application/json",
                },
                json=payload,
                timeout=15,
            )

            print(f"\n  HTTP Status: {r.status_code}")
            print(f"  Response body:\n")

            import json
            try:
                body = r.json()
                print("  " + json.dumps(body, indent=4).replace("\n", "\n  "))
            except Exception:
                print(f"  {r.text}")

            if r.status_code in (200, 201):
                ok(f"Call created successfully — vapi_call_id={r.json().get('id')}")
                return True
            else:
                fail(f"Vapi rejected the call request (status {r.status_code})")
                return False

        except Exception as e:
            fail(f"Network error firing call: {e}")
            return False


# ─────────────────────────────────────────────────────────────────────────────
# Main
# ─────────────────────────────────────────────────────────────────────────────

async def main():
    target_campaign_id = sys.argv[1] if len(sys.argv) > 1 else None

    print("\n" + "="*60)
    print("  LAUNCH DIAGNOSTIC")
    print("="*60)

    # Set up a database session
    engine = create_async_engine(settings.DATABASE_URL, echo=False)
    async_session = sessionmaker(engine, class_=AsyncSession, expire_on_commit=False)

    async with async_session() as db:
        # Check 1 — database state
        campaign = await check_database(db, target_campaign_id)
        if not campaign:
            print("\nDiagnostic stopped — fix the database issue above first.\n")
            return

        # Check 2 — API key
        key_ok = await check_api_key()
        if not key_ok:
            print("\nDiagnostic stopped — fix the API key first.\n")
            return

        # Check 3 — assistant
        assistant_ok = await check_assistant(campaign)

        # Check 4 — phone number
        phone_ok = await check_phone_number()

        # Check 5 — pending contacts
        pending = await check_pending_contacts(db, campaign)

        # If contacts are stuck in dialling, reset them automatically then fire
        if assistant_ok and phone_ok and not pending:
            # Check if there are dialling contacts we can reset
            stuck_result = await db.execute(
                select(Contact).where(
                    Contact.campaign_id == campaign.id,
                    Contact.status.in_(["dialling", "failed"]),
                )
            )
            stuck = stuck_result.scalars().all()
            if stuck:
                head("CHECK 6 — Auto-resetting stuck contacts")
                for c in stuck:
                    c.status = "pending"
                    c.vapi_call_id = None
                    c.skip_reason = None
                await db.commit()
                ok(f"Reset {len(stuck)} contact(s) to pending")
                pending = stuck  # use them for the test call

        # Check 6 — fire a test call if everything looks good
        if assistant_ok and phone_ok and pending:
            print(f"\n  All checks passed. Firing a test call to: {pending[0].name} {pending[0].phone_number}")
            await fire_test_call(campaign, pending[0])
        else:
            print(f"\n  Skipping test call — fix the issues above first.")

    print("\n" + "="*60 + "\n")
    await engine.dispose()


if __name__ == "__main__":
    asyncio.run(main())
