# tests/test_analytics.py
# ─────────────────────────────────────────────────────────────────────────────
# Tests for the analytics endpoints:
#
#   GET /analytics/campaigns/{id}/summary    — aggregate stats
#   GET /analytics/campaigns/{id}/leads      — interested calls only
#   GET /analytics/campaigns/{id}/calls      — all calls with filters
#   GET /analytics/calls/{id}/transcript     — full transcript for one call
#
# All endpoints require authentication and enforce org isolation.
# ─────────────────────────────────────────────────────────────────────────────

import pytest


class TestCampaignSummary:
    """GET /analytics/campaigns/{id}/summary"""

    async def test_returns_200_for_authorised_user(self, client, seed, client_token):
        """Client admin can fetch a summary for their own campaign."""
        resp = await client.get(
            f"/analytics/campaigns/{seed['campaign_id']}/summary",
            headers={"Authorization": f"Bearer {client_token}"},
        )
        assert resp.status_code == 200

    async def test_summary_has_required_fields(self, client, seed, client_token):
        """Summary response must include all the fields the frontend stat cards use."""
        resp = await client.get(
            f"/analytics/campaigns/{seed['campaign_id']}/summary",
            headers={"Authorization": f"Bearer {client_token}"},
        )
        data = resp.json()
        required = [
            "total_contacts", "answered", "unanswered", "answer_rate",
            "outcomes", "total_cost", "cost_per_answered",
            "avg_duration_seconds", "top_questions", "sentiment_breakdown",
        ]
        for field in required:
            assert field in data, f"Missing field: {field}"

    async def test_outcomes_breakdown_includes_all_outcome_types(self, client, seed, client_token):
        """The outcomes dict must have all 6 outcome keys (even if some are zero)."""
        resp = await client.get(
            f"/analytics/campaigns/{seed['campaign_id']}/summary",
            headers={"Authorization": f"Bearer {client_token}"},
        )
        outcomes = resp.json()["outcomes"]
        expected_keys = ["interested", "not_interested", "callback", "transferred", "opted_out", "unanswered"]
        for key in expected_keys:
            assert key in outcomes, f"Missing outcome key: {key}"

    async def test_seeded_data_counts_match(self, client, seed, client_token):
        """
        The seeded campaign has 4 answered calls and 1 unanswered.
        Verify the summary counts reflect that.
        """
        resp = await client.get(
            f"/analytics/campaigns/{seed['campaign_id']}/summary",
            headers={"Authorization": f"Bearer {client_token}"},
        )
        data = resp.json()
        # 4 answered (interested×2, not_interested×1, callback×1) + 1 unanswered
        assert data["answered"] == 4
        assert data["unanswered"] == 1
        assert data["total_contacts"] == 5
        assert data["outcomes"]["interested"] == 2
        assert data["outcomes"]["not_interested"] == 1
        assert data["outcomes"]["callback"] == 1

    async def test_unauthenticated_returns_422(self, client, seed):
        """No Authorization header → 422 (FastAPI treats a missing required header as a validation error)."""
        resp = await client.get(f"/analytics/campaigns/{seed['campaign_id']}/summary")
        assert resp.status_code == 422

    async def test_other_org_returns_403(self, client, seed, other_token):
        """User from another org cannot see this campaign's summary."""
        resp = await client.get(
            f"/analytics/campaigns/{seed['campaign_id']}/summary",
            headers={"Authorization": f"Bearer {other_token}"},
        )
        assert resp.status_code == 403

    async def test_nonexistent_campaign_returns_404(self, client, client_token):
        """Unknown campaign ID returns 404."""
        resp = await client.get(
            "/analytics/campaigns/00000000-0000-0000-0000-000000000000/summary",
            headers={"Authorization": f"Bearer {client_token}"},
        )
        assert resp.status_code == 404


class TestCampaignLeads:
    """GET /analytics/campaigns/{id}/leads — interested calls only, sorted by lead score."""

    async def test_returns_only_interested_calls(self, client, seed, client_token):
        """Leads endpoint must only return calls with outcome='interested'."""
        resp = await client.get(
            f"/analytics/campaigns/{seed['campaign_id']}/leads",
            headers={"Authorization": f"Bearer {client_token}"},
        )
        assert resp.status_code == 200
        leads = resp.json()
        # There are 2 interested calls in the seed data (Alice, Eve)
        assert len(leads) == 2
        # None of them should have a non-interested outcome
        for lead in leads:
            # Leads don't return outcome — they're implicitly all "interested"
            assert "contact_name" in lead
            assert "lead_score" in lead
            assert lead["lead_score"] is not None

    async def test_leads_sorted_by_score_descending(self, client, seed, client_token):
        """Leads must be sorted highest score first (Alice=9, Eve=7)."""
        resp = await client.get(
            f"/analytics/campaigns/{seed['campaign_id']}/leads",
            headers={"Authorization": f"Bearer {client_token}"},
        )
        leads = resp.json()
        assert leads[0]["contact_name"] == "Alice Auma"   # score 9
        assert leads[1]["contact_name"] == "Eve Nakato"   # score 7

    async def test_leads_response_shape(self, client, seed, client_token):
        """Each lead item has the fields needed by the Leads tab table."""
        resp = await client.get(
            f"/analytics/campaigns/{seed['campaign_id']}/leads",
            headers={"Authorization": f"Bearer {client_token}"},
        )
        lead = resp.json()[0]
        required = ["id", "contact_name", "phone_number", "summary", "lead_score", "called_at"]
        for field in required:
            assert field in lead, f"Missing field: {field}"

    async def test_leads_search_filters_by_name(self, client, seed, client_token):
        """Search parameter filters leads by contact name (case insensitive)."""
        resp = await client.get(
            f"/analytics/campaigns/{seed['campaign_id']}/leads?search=alice",
            headers={"Authorization": f"Bearer {client_token}"},
        )
        assert resp.status_code == 200
        leads = resp.json()
        assert len(leads) == 1
        assert leads[0]["contact_name"] == "Alice Auma"

    async def test_leads_search_no_match_returns_empty(self, client, seed, client_token):
        """Search with a name that matches nobody returns an empty list."""
        resp = await client.get(
            f"/analytics/campaigns/{seed['campaign_id']}/leads?search=XYZNobody",
            headers={"Authorization": f"Bearer {client_token}"},
        )
        assert resp.status_code == 200
        assert resp.json() == []

    async def test_other_org_returns_403(self, client, seed, other_token):
        """Cross-org access denied for leads too."""
        resp = await client.get(
            f"/analytics/campaigns/{seed['campaign_id']}/leads",
            headers={"Authorization": f"Bearer {other_token}"},
        )
        assert resp.status_code == 403


class TestCampaignCalls:
    """GET /analytics/campaigns/{id}/calls — all calls with optional filters."""

    async def test_returns_all_calls_by_default(self, client, seed, client_token):
        """Without filters, all 5 seeded calls are returned."""
        resp = await client.get(
            f"/analytics/campaigns/{seed['campaign_id']}/calls",
            headers={"Authorization": f"Bearer {client_token}"},
        )
        assert resp.status_code == 200
        assert len(resp.json()) == 5

    async def test_outcome_filter_works(self, client, seed, client_token):
        """Filtering by outcome=interested returns only the 2 interested calls."""
        resp = await client.get(
            f"/analytics/campaigns/{seed['campaign_id']}/calls?outcome=interested",
            headers={"Authorization": f"Bearer {client_token}"},
        )
        calls = resp.json()
        assert len(calls) == 2
        for call in calls:
            assert call["outcome"] == "interested"

    async def test_search_filter_works(self, client, seed, client_token):
        """Searching by name filters correctly."""
        resp = await client.get(
            f"/analytics/campaigns/{seed['campaign_id']}/calls?search=Bob",
            headers={"Authorization": f"Bearer {client_token}"},
        )
        calls = resp.json()
        assert len(calls) == 1
        assert calls[0]["contact_name"] == "Bob Okello"

    async def test_calls_response_shape(self, client, seed, client_token):
        """Each call item has the fields needed by the Transcripts tab table."""
        resp = await client.get(
            f"/analytics/campaigns/{seed['campaign_id']}/calls",
            headers={"Authorization": f"Bearer {client_token}"},
        )
        call = resp.json()[0]
        required = ["id", "contact_name", "phone_number", "status", "outcome",
                    "duration_seconds", "cost_usd", "sentiment", "called_at"]
        for field in required:
            assert field in call, f"Missing field: {field}"

    async def test_pagination_page_2_returns_empty_for_small_dataset(self, client, seed, client_token):
        """Page 2 with per_page=20 is empty when there are only 5 calls."""
        resp = await client.get(
            f"/analytics/campaigns/{seed['campaign_id']}/calls?page=2&per_page=20",
            headers={"Authorization": f"Bearer {client_token}"},
        )
        assert resp.status_code == 200
        assert resp.json() == []

    async def test_other_org_returns_403(self, client, seed, other_token):
        """Cross-org access denied for calls."""
        resp = await client.get(
            f"/analytics/campaigns/{seed['campaign_id']}/calls",
            headers={"Authorization": f"Bearer {other_token}"},
        )
        assert resp.status_code == 403


class TestGetTranscript:
    """GET /analytics/calls/{id}/transcript — full transcript for one call."""

    async def test_returns_transcript_for_answered_call(self, client, seed, client_token):
        """Fetching an answered call's transcript returns the full record."""
        call_id = seed["interested_call_id"]  # Alice Auma — has a transcript
        resp = await client.get(
            f"/analytics/calls/{call_id}/transcript",
            headers={"Authorization": f"Bearer {client_token}"},
        )
        assert resp.status_code == 200

    async def test_transcript_response_shape(self, client, seed, client_token):
        """Transcript response has all fields the TranscriptPanel component needs."""
        call_id = seed["interested_call_id"]
        resp = await client.get(
            f"/analytics/calls/{call_id}/transcript",
            headers={"Authorization": f"Bearer {client_token}"},
        )
        data = resp.json()
        required = [
            "call_id", "contact_name", "outcome", "sentiment", "lead_score",
            "summary", "duration_seconds", "called_at", "transcript",
            "recording_url", "stereo_recording_url",
        ]
        for field in required:
            assert field in data, f"Missing field: {field}"

    async def test_transcript_contains_conversation_turns(self, client, seed, client_token):
        """The transcript array has the speaker/text/timestamp structure."""
        call_id = seed["interested_call_id"]
        resp = await client.get(
            f"/analytics/calls/{call_id}/transcript",
            headers={"Authorization": f"Bearer {client_token}"},
        )
        transcript = resp.json()["transcript"]
        assert len(transcript) >= 1
        turn = transcript[0]
        assert "speaker" in turn
        assert "text" in turn
        assert "timestamp" in turn

    async def test_recording_urls_are_null_when_not_recorded(self, client, seed, client_token):
        """When recording_enabled=false, recording URLs should be null."""
        call_id = seed["interested_call_id"]
        resp = await client.get(
            f"/analytics/calls/{call_id}/transcript",
            headers={"Authorization": f"Bearer {client_token}"},
        )
        data = resp.json()
        # Seeded calls don't have recording URLs
        assert data["recording_url"] is None
        assert data["stereo_recording_url"] is None

    async def test_not_found_returns_404(self, client, client_token):
        """Unknown call ID returns 404."""
        resp = await client.get(
            "/analytics/calls/00000000-0000-0000-0000-000000000000/transcript",
            headers={"Authorization": f"Bearer {client_token}"},
        )
        assert resp.status_code == 404

    async def test_other_org_returns_403(self, client, seed, other_token):
        """Cross-org access denied for individual call transcripts."""
        call_id = seed["interested_call_id"]
        resp = await client.get(
            f"/analytics/calls/{call_id}/transcript",
            headers={"Authorization": f"Bearer {other_token}"},
        )
        assert resp.status_code == 403

    async def test_unauthenticated_returns_422(self, client, seed):
        """No Authorization header → 422 (missing required header = validation error)."""
        call_id = seed["interested_call_id"]
        resp = await client.get(f"/analytics/calls/{call_id}/transcript")
        assert resp.status_code == 422
