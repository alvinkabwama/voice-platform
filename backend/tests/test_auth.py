# tests/test_auth.py
# ─────────────────────────────────────────────────────────────────────────────
# Tests for POST /auth/login
#
# Covers:
#   - Successful login for each user type (admin, client admin, analyst)
#   - Response shape (access_token, user fields present)
#   - Wrong password → 401
#   - Unknown email → 401
#   - Missing fields → 422 validation error
#   - JWT contains expected claims
# ─────────────────────────────────────────────────────────────────────────────

import pytest
from jose import jwt
from app.config import settings as app_settings


class TestLoginSuccess:
    """Successful login cases — different user types should all be able to log in."""

    async def test_login_returns_access_token(self, client, seed):
        """Logging in with valid credentials returns a 200 with an access_token."""
        resp = await client.post(
            "/auth/login",
            json={"email": seed["admin_email"], "password": seed["admin_password"]},
        )
        assert resp.status_code == 200
        data = resp.json()
        # Must have an access token — this is what the frontend stores
        assert "access_token" in data
        assert isinstance(data["access_token"], str)
        assert len(data["access_token"]) > 0

    async def test_login_returns_user_profile(self, client, seed):
        """Login response includes the full user profile needed by the frontend."""
        resp = await client.post(
            "/auth/login",
            json={"email": seed["client_email"], "password": seed["client_password"]},
        )
        assert resp.status_code == 200
        user = resp.json()["user"]
        # All fields the frontend stores in the auth store must be present
        assert user["email"] == seed["client_email"]
        assert "id" in user
        assert "full_name" in user
        assert "org_id" in user
        assert "org_role" in user
        assert "org_name" in user
        assert "user_role" in user

    async def test_login_admin_org_role(self, client, seed):
        """Octech admin gets org_role='admin' so the frontend shows the Admin Panel nav."""
        resp = await client.post(
            "/auth/login",
            json={"email": seed["admin_email"], "password": seed["admin_password"]},
        )
        assert resp.json()["user"]["org_role"] == "admin"

    async def test_login_client_org_role(self, client, seed):
        """Client user gets org_role='client' — limits what campaigns they can see."""
        resp = await client.post(
            "/auth/login",
            json={"email": seed["client_email"], "password": seed["client_password"]},
        )
        assert resp.json()["user"]["org_role"] == "client"

    async def test_login_analyst_user_role(self, client, seed):
        """Analyst gets user_role='analyst' — the frontend uses this to disable settings editing."""
        resp = await client.post(
            "/auth/login",
            json={"email": seed["analyst_email"], "password": seed["analyst_password"]},
        )
        assert resp.json()["user"]["user_role"] == "analyst"

    async def test_login_jwt_contains_expected_claims(self, client, seed):
        """The JWT token encodes sub, org_id, org_role, user_role — used by the middleware."""
        resp = await client.post(
            "/auth/login",
            json={"email": seed["client_email"], "password": seed["client_password"]},
        )
        token = resp.json()["access_token"]
        # Decode without verification to inspect the payload (backend verifies on each request)
        payload = jwt.decode(token, app_settings.SECRET_KEY, algorithms=["HS256"])
        assert "sub" in payload          # user ID
        assert "org_id" in payload       # org UUID
        assert "org_role" in payload     # admin or client
        assert "user_role" in payload    # admin or analyst


class TestLoginFailure:
    """Cases that should be rejected — wrong credentials or malformed requests."""

    async def test_wrong_password_returns_401(self, client, seed):
        """A correct email with the wrong password must return 401, not 200."""
        resp = await client.post(
            "/auth/login",
            json={"email": seed["client_email"], "password": "WrongPassword!"},
        )
        assert resp.status_code == 401
        assert "Invalid" in resp.json()["detail"]

    async def test_unknown_email_returns_401(self, client):
        """An email that does not exist in the database returns 401."""
        resp = await client.post(
            "/auth/login",
            json={"email": "nobody@nowhere.com", "password": "SomePassword!"},
        )
        assert resp.status_code == 401

    async def test_missing_password_returns_422(self, client):
        """Omitting a required field (password) returns a 422 validation error."""
        resp = await client.post(
            "/auth/login",
            json={"email": "someone@example.com"},
        )
        assert resp.status_code == 422

    async def test_missing_email_returns_422(self, client):
        """Omitting email returns a 422 validation error."""
        resp = await client.post(
            "/auth/login",
            json={"password": "SomePassword!"},
        )
        assert resp.status_code == 422

    async def test_empty_body_returns_422(self, client):
        """Sending an empty JSON body returns a 422 validation error."""
        resp = await client.post("/auth/login", json={})
        assert resp.status_code == 422

    async def test_missing_auth_header_returns_422(self, client):
        """
        The Authorization header is declared as a required parameter (Header(...)).
        FastAPI returns 422 (Unprocessable Entity) when a required header is absent —
        the same as a missing required body field.
        """
        resp = await client.get("/campaigns")
        assert resp.status_code == 422

    async def test_invalid_token_returns_401(self, client):
        """An invalid (garbage) JWT token value triggers the 401 from our auth dependency."""
        resp = await client.get(
            "/campaigns",
            headers={"Authorization": "Bearer this.is.not.a.valid.jwt"},
        )
        assert resp.status_code == 401
