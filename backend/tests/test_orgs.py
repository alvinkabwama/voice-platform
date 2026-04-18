# tests/test_orgs.py
# ─────────────────────────────────────────────────────────────────────────────
# Tests for GET /orgs — returns all organisations on the platform.
# This endpoint is Octech admin only.
# ─────────────────────────────────────────────────────────────────────────────

import pytest


class TestGetOrgs:
    """GET /orgs — admin-only organisation listing."""

    async def test_admin_can_list_orgs(self, client, seed, admin_token):
        """Octech admin gets a 200 with all organisations."""
        resp = await client.get(
            "/orgs",
            headers={"Authorization": f"Bearer {admin_token}"},
        )
        assert resp.status_code == 200
        orgs = resp.json()
        # At least the 3 test orgs we seeded
        assert len(orgs) >= 3

    async def test_response_shape(self, client, seed, admin_token):
        """Each org item has the fields the Admin Panel page needs."""
        resp = await client.get(
            "/orgs",
            headers={"Authorization": f"Bearer {admin_token}"},
        )
        org = resp.json()[0]
        assert "id" in org
        assert "name" in org

    async def test_client_user_blocked(self, client, seed, client_token):
        """A client org admin (not Octech) cannot list organisations — returns 403."""
        resp = await client.get(
            "/orgs",
            headers={"Authorization": f"Bearer {client_token}"},
        )
        assert resp.status_code == 403

    async def test_analyst_blocked(self, client, seed, analyst_token):
        """Analyst users cannot list organisations — returns 403."""
        resp = await client.get(
            "/orgs",
            headers={"Authorization": f"Bearer {analyst_token}"},
        )
        assert resp.status_code == 403

    async def test_unauthenticated_returns_422(self, client):
        """No Authorization header → 422 (missing required header = validation error)."""
        resp = await client.get("/orgs")
        assert resp.status_code == 422
