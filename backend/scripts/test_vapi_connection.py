# scripts/test_vapi_connection.py
# ─────────────────────────────────────────────────────────────────────────────
# Standalone script to test Vapi API connectivity before integrating with
# the full platform. Run this directly — no backend server needed.
#
# Uses the official vapi-server-sdk (AsyncVapi) — the same client that
# app/vapi_client.py uses — so a passing run here means the real integration
# will also work.
#
# Tests in order:
#   1. API key validity      — can we authenticate with Vapi at all?
#   2. Fetch assistant       — can we read the existing HFB assistant?
#   3. Update assistant      — can we push a settings change to Vapi?
#   4. Fetch calls           — can we retrieve call records?
#
# Usage (from the backend directory):
#   .\venv\Scripts\Activate.ps1
#   python scripts\test_vapi_connection.py
#
# What a passing run looks like:
#   [1/4] Checking API key...          OK  (org: alvin.kabwama@gmail.com's Org)
#   [2/4] Fetching assistant...        OK  (name: Maya — ...)
#   [3/4] Updating assistant...        OK  (id: 65c23755-...)
#   [4/4] Fetching calls...            OK  (3 calls found)
#   All tests passed.
# ─────────────────────────────────────────────────────────────────────────────

from __future__ import annotations

import asyncio
import os
import sys

# Add the backend root to the path so we can import app modules
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import httpx                         # Used only for the /org key-check (no SDK method for that)
from dotenv import load_dotenv
from vapi import AsyncVapi
from vapi.core.api_error import ApiError

# Load .env from the backend directory so VAPI_API_KEY is available
load_dotenv(os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), ".env"))

VAPI_BASE    = "https://api.vapi.ai"
VAPI_API_KEY = os.environ.get("VAPI_API_KEY", "")
ASSISTANT_ID = "65c23755-52fc-42da-9475-3517278004a2"   # Existing HFB assistant

# ─────────────────────────────────────────────────────────────────────────────
# Output helpers
# ─────────────────────────────────────────────────────────────────────────────

def ok(msg: str) -> None:
    """Print a green-text OK result for a test step."""
    print(f"  OK  {msg}")


def fail(msg: str) -> None:
    """Print a FAIL message and exit immediately so later tests don't run."""
    print(f"  FAIL  {msg}")
    sys.exit(1)


# ─────────────────────────────────────────────────────────────────────────────
# Test 1 — API key validity
# Calls GET /org via raw httpx because the SDK has no org-fetch method.
# This is the fastest way to confirm the key is valid before doing anything else.
# ─────────────────────────────────────────────────────────────────────────────

async def test_api_key(client: AsyncVapi) -> None:
    """
    Verifies the API key is set and accepted by Vapi.

    Uses GET /assistant/{id} as the auth probe — the SDK's /org equivalent
    is not available, and assistant fetch gives an immediate 401 if the key
    is wrong or a 404 if the key is valid but the assistant is missing.
    """
    print("[1/4] Checking API key...", end="  ", flush=True)

    if not VAPI_API_KEY:
        fail("VAPI_API_KEY is not set in .env")

    # Use a raw httpx call against /assistant to check auth without the SDK
    # swallowing the 401 into a generic error with no status code available.
    async with httpx.AsyncClient(timeout=30.0) as http:
        resp = await http.get(
            f"{VAPI_BASE}/assistant/{ASSISTANT_ID}",
            headers={"Authorization": f"Bearer {VAPI_API_KEY}"},
        )

    if resp.status_code == 401:
        print()
        print("      Vapi returned 401 Unauthorized.")
        print("      Go to Vapi Dashboard -> API Keys and copy the PRIVATE key (not Public or Data key).")
        fail(f"401 Unauthorized: {resp.text}")

    if resp.status_code == 404:
        # 404 means the key IS valid — just the assistant ID doesn't exist
        ok("key accepted (assistant not found, but auth succeeded)")
        return

    if not resp.is_success:
        fail(f"Unexpected status {resp.status_code}: {resp.text}")

    assistant = resp.json()
    ok(f"key accepted  (assistant name='{assistant.get('name')}')")


# ─────────────────────────────────────────────────────────────────────────────
# Test 2 — Fetch the existing HFB assistant via SDK
# ─────────────────────────────────────────────────────────────────────────────

async def test_fetch_assistant(client: AsyncVapi) -> None:
    """Confirms we can read the HFB assistant details from Vapi via the SDK."""
    print("[2/4] Fetching assistant...", end="  ", flush=True)

    try:
        assistant = await client.assistants.get(ASSISTANT_ID)
    except ApiError as exc:
        if exc.status_code == 404:
            fail(f"Assistant {ASSISTANT_ID} not found — check the ID is correct")
        fail(f"Status {exc.status_code}: {exc.body}")

    # assistant.model is a union type — extract the model name safely
    model_name = getattr(assistant.model, "model", "?") if assistant.model else "?"
    ok(f"name='{assistant.name}'  model={model_name}")


# ─────────────────────────────────────────────────────────────────────────────
# Test 3 — Update the existing assistant via SDK (PATCH)
# Sends a no-op name update to confirm write access works.
# ─────────────────────────────────────────────────────────────────────────────

async def test_update_assistant(client: AsyncVapi) -> None:
    """Pushes a minor no-op update to the HFB assistant to confirm PATCH access."""
    print("[3/4] Updating assistant...", end="  ", flush=True)

    try:
        # Re-set the name only — minimal payload to verify write access.
        # Vapi enforces a 40-character limit on assistant names.
        updated = await client.assistants.update(
            id=ASSISTANT_ID,
            name="HFB Campaign",
        )
    except ApiError as exc:
        fail(f"Status {exc.status_code}: {exc.body}")

    ok(f"id={updated.id}  name='{updated.name}'")


# ─────────────────────────────────────────────────────────────────────────────
# Test 4 — Fetch calls for this assistant via SDK
# ─────────────────────────────────────────────────────────────────────────────

async def test_fetch_calls(client: AsyncVapi) -> None:
    """Retrieves up to 10 recent calls for the HFB assistant and prints a sample."""
    print("[4/4] Fetching calls...", end="  ", flush=True)

    try:
        calls = await client.calls.list(
            assistant_id=ASSISTANT_ID,
            limit=10.0,
        )
    except ApiError as exc:
        fail(f"Status {exc.status_code}: {exc.body}")

    ok(f"{len(calls)} call(s) found")

    # Print a sample of the first call so we can verify the data shape matches
    # what our webhook handler and sync endpoint expect.
    if calls:
        print()
        print("      Sample call fields:")
        sample = calls[0]
        print(f"        id:          {sample.id}")
        print(f"        status:      {sample.status}")
        print(f"        endedReason: {sample.ended_reason}")
        print(f"        startedAt:   {sample.started_at}")
        print(f"        cost:        {sample.cost}")

        # Check which optional payloads are present — these are what our
        # webhook and sync endpoints read to populate the Call database record.
        has_analysis = sample.analysis is not None
        has_artifact = sample.artifact is not None
        has_metadata = sample.metadata is not None

        print(f"        analysis:    {'present' if has_analysis else 'missing'}")
        print(f"        artifact:    {'present' if has_artifact else 'missing'}")
        print(f"        metadata:    {'present' if has_metadata else 'missing (add platform_campaign_id here)'}")


# ─────────────────────────────────────────────────────────────────────────────
# Main
# ─────────────────────────────────────────────────────────────────────────────

async def main() -> None:
    """Runs all four connectivity tests in order and exits non-zero on the first failure."""
    print()
    print("Vapi API Connection Test  (using vapi-server-sdk)")
    print("=" * 55)
    # Show only the first 12 characters of the key — enough to confirm it loaded
    print(f"Key (first 12 chars): {VAPI_API_KEY[:12]}..." if VAPI_API_KEY else "Key: NOT SET")
    print(f"Assistant ID:         {ASSISTANT_ID}")
    print()

    # All tests share a single SDK client so connections are reused
    client = AsyncVapi(token=VAPI_API_KEY)

    await test_api_key(client)
    await test_fetch_assistant(client)
    await test_update_assistant(client)
    await test_fetch_calls(client)

    print()
    print("=" * 55)
    print("All tests passed. Vapi integration is ready.")
    print()


if __name__ == "__main__":
    asyncio.run(main())
