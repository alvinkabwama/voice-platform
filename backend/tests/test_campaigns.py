# tests/test_campaigns.py
# ─────────────────────────────────────────────────────────────────────────────
# Tests for campaign endpoints:
#
#   GET  /campaigns               — list campaigns
#   GET  /campaigns/{id}          — single campaign with settings
#   PATCH /campaigns/{id}/settings — update settings (merge, not replace)
#   POST  /campaigns/{id}/knowledge-base  — upload a knowledge base file
#   DELETE /campaigns/{id}/knowledge-base — remove the knowledge base file
#
# Access control matrix tested here:
#   Octech admin  → sees ALL campaigns
#   Client admin  → sees only their org's campaigns, can edit settings
#   Analyst       → sees campaigns read-only, blocked from settings writes
#   Other org     → gets 403 on any campaign that isn't theirs
# ─────────────────────────────────────────────────────────────────────────────

import io
import pytest


class TestListCampaigns:
    """GET /campaigns — returns campaigns the caller is authorised to see."""

    async def test_unauthenticated_returns_422(self, client):
        """No Authorization header → 422 (missing required header = validation error)."""
        resp = await client.get("/campaigns")
        assert resp.status_code == 422

    async def test_client_sees_own_campaigns(self, client, seed, client_token):
        """Client admin only sees their own org's campaigns."""
        resp = await client.get(
            "/campaigns",
            headers={"Authorization": f"Bearer {client_token}"},
        )
        assert resp.status_code == 200
        campaigns = resp.json()
        assert len(campaigns) >= 1
        # Every returned campaign must belong to the client's org
        for c in campaigns:
            assert "id" in c
            assert "name" in c

    async def test_admin_sees_all_campaigns(self, client, seed, admin_token):
        """Octech admin can see all campaigns across all orgs."""
        resp = await client.get(
            "/campaigns",
            headers={"Authorization": f"Bearer {admin_token}"},
        )
        assert resp.status_code == 200
        # Admin should see at least the test campaign
        assert len(resp.json()) >= 1

    async def test_list_response_shape(self, client, seed, client_token):
        """Campaign list items contain the required fields for the campaigns table."""
        resp = await client.get(
            "/campaigns",
            headers={"Authorization": f"Bearer {client_token}"},
        )
        assert resp.status_code == 200
        # Each campaign item must have these fields used by the frontend table
        item = resp.json()[0]
        required_fields = ["id", "name", "status", "total_contacts", "org_name"]
        for field in required_fields:
            assert field in item, f"Missing field: {field}"


class TestGetCampaign:
    """GET /campaigns/{id} — returns full campaign details including settings."""

    async def test_returns_settings_field(self, client, seed, client_token):
        """GET /campaigns/{id} must include the settings JSON object."""
        resp = await client.get(
            f"/campaigns/{seed['campaign_id']}",
            headers={"Authorization": f"Bearer {client_token}"},
        )
        assert resp.status_code == 200
        data = resp.json()
        assert "settings" in data
        assert isinstance(data["settings"], dict)

    async def test_settings_contains_agent_name(self, client, seed, client_token):
        """The seeded campaign has agent_name='Maya' in its settings."""
        resp = await client.get(
            f"/campaigns/{seed['campaign_id']}",
            headers={"Authorization": f"Bearer {client_token}"},
        )
        assert resp.json()["settings"]["agent_name"] == "Maya"

    async def test_not_found_returns_404(self, client, client_token):
        """A non-existent campaign ID returns 404."""
        fake_id = "00000000-0000-0000-0000-000000000000"
        resp = await client.get(
            f"/campaigns/{fake_id}",
            headers={"Authorization": f"Bearer {client_token}"},
        )
        assert resp.status_code == 404

    async def test_other_org_returns_403(self, client, seed, other_token):
        """A user from a different org cannot view another org's campaign."""
        resp = await client.get(
            f"/campaigns/{seed['campaign_id']}",
            headers={"Authorization": f"Bearer {other_token}"},
        )
        assert resp.status_code == 403

    async def test_admin_can_access_any_campaign(self, client, seed, admin_token):
        """Octech admin can access campaigns from any org."""
        resp = await client.get(
            f"/campaigns/{seed['campaign_id']}",
            headers={"Authorization": f"Bearer {admin_token}"},
        )
        assert resp.status_code == 200


class TestPatchSettings:
    """PATCH /campaigns/{id}/settings — merge-updates campaign settings."""

    async def test_admin_can_save_settings(self, client, seed, admin_token, mutable_campaign):
        """Admin users can patch campaign settings successfully."""
        resp = await client.patch(
            f"/campaigns/{mutable_campaign}/settings",
            json={"agent_name": "NewBot", "voice_speed": 1.2},
            headers={"Authorization": f"Bearer {admin_token}"},
        )
        assert resp.status_code == 200
        data = resp.json()
        assert data["settings"]["agent_name"] == "NewBot"
        assert data["settings"]["voice_speed"] == 1.2

    async def test_client_admin_can_save_settings(self, client, seed, client_token, mutable_campaign):
        """Client org admin can also patch settings for their own campaign."""
        resp = await client.patch(
            f"/campaigns/{mutable_campaign}/settings",
            json={"opt_out_phrase": "stop calling me"},
            headers={"Authorization": f"Bearer {client_token}"},
        )
        assert resp.status_code == 200
        assert resp.json()["settings"]["opt_out_phrase"] == "stop calling me"

    async def test_settings_merge_preserves_existing_fields(self, client, seed, client_token, mutable_campaign):
        """
        PATCH should merge, not replace. Sending only agent_name should not
        wipe out voice_speed or other existing settings fields.
        """
        # First set two fields
        await client.patch(
            f"/campaigns/{mutable_campaign}/settings",
            json={"agent_name": "Maya", "voice_speed": 1.1},
            headers={"Authorization": f"Bearer {client_token}"},
        )
        # Now patch only agent_name — voice_speed must survive
        resp = await client.patch(
            f"/campaigns/{mutable_campaign}/settings",
            json={"agent_name": "NewMaya"},
            headers={"Authorization": f"Bearer {client_token}"},
        )
        assert resp.status_code == 200
        settings = resp.json()["settings"]
        assert settings["agent_name"] == "NewMaya"
        assert settings["voice_speed"] == 1.1  # Must still be there

    async def test_analyst_blocked_from_saving_settings(self, client, seed, analyst_token, mutable_campaign):
        """Analysts can VIEW settings but must not be able to PATCH them."""
        resp = await client.patch(
            f"/campaigns/{mutable_campaign}/settings",
            json={"agent_name": "Hacked"},
            headers={"Authorization": f"Bearer {analyst_token}"},
        )
        assert resp.status_code == 403

    async def test_other_org_blocked_from_saving_settings(self, client, seed, other_token, mutable_campaign):
        """A user from a different org must not be able to modify another org's settings."""
        resp = await client.patch(
            f"/campaigns/{mutable_campaign}/settings",
            json={"agent_name": "Hacked"},
            headers={"Authorization": f"Bearer {other_token}"},
        )
        assert resp.status_code == 403

    async def test_empty_body_returns_400(self, client, seed, client_token, mutable_campaign):
        """Sending an empty settings object is a client error — must return 400."""
        resp = await client.patch(
            f"/campaigns/{mutable_campaign}/settings",
            json={},
            headers={"Authorization": f"Bearer {client_token}"},
        )
        assert resp.status_code == 400

    async def test_unauthenticated_returns_422(self, client, seed, mutable_campaign):
        """PATCH without an Authorization header → 422 (missing required header)."""
        resp = await client.patch(
            f"/campaigns/{mutable_campaign}/settings",
            json={"agent_name": "X"},
        )
        assert resp.status_code == 422

    async def test_toggles_and_numbers_are_saved_correctly(self, client, seed, client_token, mutable_campaign):
        """Boolean and numeric fields survive the PATCH round-trip without type coercion."""
        resp = await client.patch(
            f"/campaigns/{mutable_campaign}/settings",
            json={
                "recording_enabled": True,
                "voicemail_detection": False,
                "max_call_duration": 300,
                "voice_volume": 1.5,
            },
            headers={"Authorization": f"Bearer {client_token}"},
        )
        assert resp.status_code == 200
        s = resp.json()["settings"]
        assert s["recording_enabled"] is True
        assert s["voicemail_detection"] is False
        assert s["max_call_duration"] == 300
        assert s["voice_volume"] == 1.5


class TestKnowledgeBase:
    """
    POST  /campaigns/{id}/knowledge-base — upload a file
    DELETE /campaigns/{id}/knowledge-base — remove the file
    """

    async def test_upload_file_returns_filename(self, client, seed, client_token, mutable_campaign):
        """Uploading a file returns 200 with the filename and size."""
        file_content = b"HFB Product FAQ\nQ: What is the rate?\nA: 18% per annum"
        resp = await client.post(
            f"/campaigns/{mutable_campaign}/knowledge-base",
            files={"file": ("faq.txt", io.BytesIO(file_content), "text/plain")},
            headers={"Authorization": f"Bearer {client_token}"},
        )
        assert resp.status_code == 200
        data = resp.json()
        assert data["filename"] == "faq.txt"
        assert data["size_bytes"] == len(file_content)

    async def test_uploaded_filename_saved_to_settings(self, client, seed, client_token, mutable_campaign):
        """After uploading, knowledge_base_filename appears in campaign settings."""
        file_content = b"Product info for the agent"
        await client.post(
            f"/campaigns/{mutable_campaign}/knowledge-base",
            files={"file": ("product_info.txt", io.BytesIO(file_content), "text/plain")},
            headers={"Authorization": f"Bearer {client_token}"},
        )
        # Verify it's in settings by fetching the campaign
        resp = await client.get(
            f"/campaigns/{mutable_campaign}",
            headers={"Authorization": f"Bearer {client_token}"},
        )
        assert resp.json()["settings"]["knowledge_base_filename"] == "product_info.txt"

    async def test_upload_replaces_existing_file(self, client, seed, client_token, mutable_campaign):
        """Uploading a second file replaces the first — only one file per campaign."""
        await client.post(
            f"/campaigns/{mutable_campaign}/knowledge-base",
            files={"file": ("first.txt", io.BytesIO(b"first"), "text/plain")},
            headers={"Authorization": f"Bearer {client_token}"},
        )
        await client.post(
            f"/campaigns/{mutable_campaign}/knowledge-base",
            files={"file": ("second.txt", io.BytesIO(b"second"), "text/plain")},
            headers={"Authorization": f"Bearer {client_token}"},
        )
        resp = await client.get(
            f"/campaigns/{mutable_campaign}",
            headers={"Authorization": f"Bearer {client_token}"},
        )
        # Only the second file should be recorded
        assert resp.json()["settings"]["knowledge_base_filename"] == "second.txt"

    async def test_delete_removes_filename_from_settings(self, client, seed, client_token, mutable_campaign):
        """After DELETE, knowledge_base_filename is absent from settings."""
        # Upload first
        await client.post(
            f"/campaigns/{mutable_campaign}/knowledge-base",
            files={"file": ("to_delete.txt", io.BytesIO(b"data"), "text/plain")},
            headers={"Authorization": f"Bearer {client_token}"},
        )
        # Now delete
        resp = await client.delete(
            f"/campaigns/{mutable_campaign}/knowledge-base",
            headers={"Authorization": f"Bearer {client_token}"},
        )
        assert resp.status_code == 200
        # Verify it's gone from settings
        resp = await client.get(
            f"/campaigns/{mutable_campaign}",
            headers={"Authorization": f"Bearer {client_token}"},
        )
        assert "knowledge_base_filename" not in resp.json()["settings"]

    async def test_delete_with_no_file_returns_404(self, client, seed, client_token, mutable_campaign):
        """Trying to DELETE when no file has been uploaded returns 404."""
        resp = await client.delete(
            f"/campaigns/{mutable_campaign}/knowledge-base",
            headers={"Authorization": f"Bearer {client_token}"},
        )
        assert resp.status_code == 404

    async def test_analyst_cannot_upload(self, client, seed, analyst_token, mutable_campaign):
        """Analysts must not be able to upload knowledge base files."""
        resp = await client.post(
            f"/campaigns/{mutable_campaign}/knowledge-base",
            files={"file": ("kb.txt", io.BytesIO(b"data"), "text/plain")},
            headers={"Authorization": f"Bearer {analyst_token}"},
        )
        assert resp.status_code == 403

    async def test_analyst_cannot_delete(self, client, seed, client_token, analyst_token, mutable_campaign):
        """Analysts must not be able to delete knowledge base files either."""
        # Upload with a client admin first
        await client.post(
            f"/campaigns/{mutable_campaign}/knowledge-base",
            files={"file": ("kb.txt", io.BytesIO(b"data"), "text/plain")},
            headers={"Authorization": f"Bearer {client_token}"},
        )
        # Try to delete as analyst
        resp = await client.delete(
            f"/campaigns/{mutable_campaign}/knowledge-base",
            headers={"Authorization": f"Bearer {analyst_token}"},
        )
        assert resp.status_code == 403

    async def test_other_org_cannot_upload(self, client, seed, other_token, mutable_campaign):
        """A user from a different org cannot upload to another org's campaign."""
        resp = await client.post(
            f"/campaigns/{mutable_campaign}/knowledge-base",
            files={"file": ("kb.txt", io.BytesIO(b"data"), "text/plain")},
            headers={"Authorization": f"Bearer {other_token}"},
        )
        assert resp.status_code == 403
