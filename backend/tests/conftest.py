# tests/conftest.py
# ─────────────────────────────────────────────────────────────────────────────
# Shared test fixtures.
#
# Architecture — why sync setup + async client:
#   The async database driver (asyncpg) binds its connections to the event loop
#   that created them. pytest-asyncio creates a NEW event loop for EACH test
#   function, so a session-scoped async engine (created in one loop) cannot be
#   used inside a test function (running in a different loop).
#
#   Solution: separate responsibilities by sync vs async:
#
#   `seed` (session-scoped, SYNC)
#       Uses psycopg2 (synchronous) to create all tables and insert baseline
#       test data ONCE for the whole session. Psycopg2 has no event loop, so
#       there is no loop mismatch. Returns a dict of IDs/credentials for tests.
#
#   `client` (function-scoped, ASYNC)
#       Creates a BRAND NEW asyncpg engine for each test — so it is always
#       tied to that test's event loop. Overrides get_db to use this engine
#       and returns an httpx.AsyncClient pointed at the FastAPI app.
#       Disposes the engine at the end of the test.
#
#   `mutable_campaign` (function-scoped, ASYNC)
#       Creates a fresh campaign per test that modifies data (settings, file
#       uploads). Tears it down after the test so the session seed stays clean.
#
# Token fixtures (admin_token, client_token, analyst_token, other_token):
#       Log in via the real /auth/login endpoint. This also validates the
#       login flow implicitly on every test run.
# ─────────────────────────────────────────────────────────────────────────────

import uuid
import pytest
import pytest_asyncio
from httpx import AsyncClient, ASGITransport
from sqlalchemy import create_engine
from sqlalchemy.ext.asyncio import create_async_engine, AsyncSession, async_sessionmaker

from app.main import app
from app.database import get_db, Base
from app.models import Organisation, User, Campaign, Call
from app.auth import hash_password

# ── Database URLs ──────────────────────────────────────────────────────────
# Sync URL (psycopg2) — used only for schema creation and seed data insertion
SYNC_DB_URL  = "postgresql+psycopg2://octech:octech2026@localhost:5432/octech_poc_test"
# Async URL (asyncpg) — used by the FastAPI app inside each test
ASYNC_DB_URL = "postgresql+asyncpg://octech:octech2026@localhost:5432/octech_poc_test"


# ── Sync seed fixture (session-scoped) ────────────────────────────────────

@pytest.fixture(scope="session")
def seed():
    """
    Creates the test database schema and inserts baseline test data.

    Uses a synchronous SQLAlchemy engine (psycopg2) with the ORM to avoid
    any asyncio event loop issues. All data here is committed once and persists
    for the whole session.

    Tests that modify data (PATCH settings, file uploads) must use the
    `mutable_campaign` fixture, which creates and tears down its own records.
    """
    from sqlalchemy.orm import Session as SyncSession

    sync_engine = create_engine(SYNC_DB_URL, echo=False)

    # Clean slate — drop all tables then recreate from current ORM models
    Base.metadata.drop_all(sync_engine)
    Base.metadata.create_all(sync_engine)

    with SyncSession(sync_engine) as session:
        # ── Organisations ──────────────────────────────────────────────────
        octech_org = Organisation(name="Octech Test",      slug="octech-test", role="admin")
        client_org = Organisation(name="Test Bank Uganda", slug="test-bank",   role="client")
        other_org  = Organisation(name="Other Bank",       slug="other-bank",  role="client")
        session.add_all([octech_org, client_org, other_org])
        session.flush()   # Assigns UUIDs without committing

        # ── Users ──────────────────────────────────────────────────────────
        admin_user   = User(organisation_id=octech_org.id, email="admin@test.octech.io",  password_hash=hash_password("Admin123!"),   full_name="Test Admin",   role="admin")
        client_user  = User(organisation_id=client_org.id, email="client@test-bank.ug",   password_hash=hash_password("Client123!"),  full_name="Test Client",  role="admin")
        analyst_user = User(organisation_id=client_org.id, email="analyst@test-bank.ug",  password_hash=hash_password("Analyst123!"), full_name="Test Analyst", role="analyst")
        other_user   = User(organisation_id=other_org.id,  email="other@other-bank.ug",   password_hash=hash_password("Other123!"),   full_name="Other User",   role="admin")
        session.add_all([admin_user, client_user, analyst_user, other_user])
        session.flush()

        # ── Campaign ───────────────────────────────────────────────────────
        campaign = Campaign(
            organisation_id=client_org.id,
            name="Test Campaign Q1",
            product="Home Mortgage",
            status="completed",
            total_contacts=5,
            settings={
                "agent_name":      "Maya",
                "voice_speed":     1.0,
                "recording_enabled": False,
                "opt_out_phrase":  "remove me",
            },
        )
        session.add(campaign)
        session.flush()

        # ── Calls — 5 records covering all outcome types ───────────────────
        calls = [
            Call(organisation_id=client_org.id, campaign_id=campaign.id,
                 contact_name="Alice Auma",  phone_number="+256700000001",
                 status="answered",   outcome="interested",    duration_seconds=180, cost_usd=0.45,
                 sentiment="positive", lead_score=9,
                 transcript=[{"speaker": "Maya",     "text": "Hello Alice",    "timestamp": "09:00:00"},
                              {"speaker": "Customer", "text": "Hi, tell me more", "timestamp": "09:00:05"}],
                 summary="Very interested in the mortgage product"),

            Call(organisation_id=client_org.id, campaign_id=campaign.id,
                 contact_name="Bob Okello",   phone_number="+256700000002",
                 status="answered",   outcome="not_interested", duration_seconds=60,  cost_usd=0.15,
                 sentiment="negative",
                 transcript=[{"speaker": "Maya", "text": "Hello Bob", "timestamp": "09:01:00"}]),

            Call(organisation_id=client_org.id, campaign_id=campaign.id,
                 contact_name="Carol Nambi",  phone_number="+256700000003",
                 status="answered",   outcome="callback",       duration_seconds=90,  cost_usd=0.225,
                 sentiment="neutral",
                 transcript=[{"speaker": "Maya", "text": "Hello Carol", "timestamp": "09:02:00"}]),

            Call(organisation_id=client_org.id, campaign_id=campaign.id,
                 contact_name="David Ssali",  phone_number="+256700000004",
                 status="unanswered", outcome="unanswered",     cost_usd=0.04),

            Call(organisation_id=client_org.id, campaign_id=campaign.id,
                 contact_name="Eve Nakato",   phone_number="+256700000005",
                 status="answered",   outcome="interested",     duration_seconds=200, cost_usd=0.50,
                 sentiment="positive", lead_score=7,
                 transcript=[{"speaker": "Maya", "text": "Hello Eve", "timestamp": "09:03:00"}],
                 summary="Interested, wants more information"),
        ]
        session.add_all(calls)
        session.commit()   # One commit — all data persists for the full session

        # Capture IDs after commit (flush assigns UUIDs, commit finalises them)
        data = {
            "octech_org_id":      str(octech_org.id),
            "client_org_id":      str(client_org.id),
            "other_org_id":       str(other_org.id),
            "admin_email":        "admin@test.octech.io",
            "admin_password":     "Admin123!",
            "client_email":       "client@test-bank.ug",
            "client_password":    "Client123!",
            "analyst_email":      "analyst@test-bank.ug",
            "analyst_password":   "Analyst123!",
            "other_email":        "other@other-bank.ug",
            "other_password":     "Other123!",
            "campaign_id":        str(campaign.id),
            "call_ids":           [str(c.id) for c in calls],
            "interested_call_id": str(calls[0].id),   # Alice — has transcript
            "unanswered_call_id": str(calls[3].id),   # David — no transcript
        }

    # Return all IDs and credentials that test functions need to reference
    yield data

    # Teardown: drop everything after the session ends
    cleanup_engine = create_engine(SYNC_DB_URL, echo=False)
    Base.metadata.drop_all(cleanup_engine)
    cleanup_engine.dispose()


# ── Async client fixture (function-scoped) ─────────────────────────────────

@pytest_asyncio.fixture
async def client(seed):
    """
    Creates a fresh async engine + httpx client for each test.

    By creating a new engine here (not reusing a session-scoped one), the
    asyncpg connections are always tied to the current test's event loop,
    avoiding the 'Future attached to a different loop' error.
    """
    # Fresh engine per test — always tied to the current event loop
    engine = create_async_engine(ASYNC_DB_URL, echo=False)
    factory = async_sessionmaker(engine, expire_on_commit=False)

    # Override get_db to point to the test database
    async def override_get_db():
        async with factory() as session:
            yield session

    app.dependency_overrides[get_db] = override_get_db

    async with AsyncClient(
        transport=ASGITransport(app=app),
        base_url="http://test",
    ) as ac:
        yield ac

    # Clean up: restore overrides and close all connections
    app.dependency_overrides.clear()
    await engine.dispose()


# ── Token fixtures ─────────────────────────────────────────────────────────
# Each token fixture makes a real login call — implicitly testing login too.

@pytest_asyncio.fixture
async def admin_token(client, seed):
    """JWT for the Octech admin (sees all campaigns across all orgs)."""
    resp = await client.post(
        "/auth/login",
        json={"email": seed["admin_email"], "password": seed["admin_password"]},
    )
    assert resp.status_code == 200, f"Admin login failed: {resp.text}"
    return resp.json()["access_token"]


@pytest_asyncio.fixture
async def client_token(client, seed):
    """JWT for the client org admin (sees only their org's campaigns)."""
    resp = await client.post(
        "/auth/login",
        json={"email": seed["client_email"], "password": seed["client_password"]},
    )
    assert resp.status_code == 200, f"Client login failed: {resp.text}"
    return resp.json()["access_token"]


@pytest_asyncio.fixture
async def analyst_token(client, seed):
    """JWT for the analyst (read-only — blocked from settings writes)."""
    resp = await client.post(
        "/auth/login",
        json={"email": seed["analyst_email"], "password": seed["analyst_password"]},
    )
    assert resp.status_code == 200, f"Analyst login failed: {resp.text}"
    return resp.json()["access_token"]


@pytest_asyncio.fixture
async def other_token(client, seed):
    """JWT for a user in a completely different org (cross-org access checks)."""
    resp = await client.post(
        "/auth/login",
        json={"email": seed["other_email"], "password": seed["other_password"]},
    )
    assert resp.status_code == 200, f"Other login failed: {resp.text}"
    return resp.json()["access_token"]


# ── Mutable campaign fixture ───────────────────────────────────────────────

@pytest_asyncio.fixture
async def mutable_campaign(seed):
    """
    Creates a fresh campaign for tests that need to modify campaign data
    (PATCH settings, file uploads). Tears it down after each test so the
    baseline seed data stays clean for other tests.

    Uses its own engine so it's tied to the current test's event loop.
    """
    engine = create_async_engine(ASYNC_DB_URL, echo=False)
    factory = async_sessionmaker(engine, expire_on_commit=False)

    camp_id = uuid.uuid4()

    # Create the campaign before the test runs
    async with factory() as session:
        camp = Campaign(
            id=camp_id,
            organisation_id=uuid.UUID(seed["client_org_id"]),
            name="Mutable Test Campaign",
            product="Test Product",
            status="running",
            total_contacts=0,
            settings={"agent_name": "Bot", "recording_enabled": False},
        )
        session.add(camp)
        await session.commit()

    yield str(camp_id)

    # Delete the campaign after the test finishes
    async with factory() as session:
        result = await session.get(Campaign, camp_id)
        if result:
            await session.delete(result)
            await session.commit()

    await engine.dispose()
