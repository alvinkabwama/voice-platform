# tests/test_calls.py
# ─────────────────────────────────────────────────────────────────────────────
# Tests for GET /calls — returns a paginated list of calls for a campaign.
#
# Covers:
#   - Access control (unauthenticated, client, admin, analyst, other org)
#   - Response shape (all required fields present)
#   - Filtering by outcome
#   - Filtering by search (contact name)
#   - Pagination (page / per_page)
#   - Invalid campaign ID → 404
#   - Cross-org access → 403
# ─────────────────────────────────────────────────────────────────────────────

import pytest


class TestListCallsAccess:
    """Access control — who can call GET /calls and what they can see."""

    async def test_unauthenticated_returns_422(self, client, seed):
        """No Authorization header → 422 (missing required header = validation error)."""
        resp = await client.get("/calls", params={"campaign_id": seed["campaign_id"]})
        assert resp.status_code == 422

    async def test_client_can_list_own_campaign_calls(self, client, seed, client_token):
        """Client admin can fetch calls for their own org's campaign."""
        resp = await client.get(
            "/calls",
            headers={"Authorization": f"Bearer {client_token}"},
            params={"campaign_id": seed["campaign_id"]},
        )
        assert resp.status_code == 200
        # Seed has 5 calls — all should be returned with default per_page=20
        assert len(resp.json()) == 5

    async def test_admin_can_list_any_campaign_calls(self, client, seed, admin_token):
        """Octech admin can access calls for any org's campaign."""
        resp = await client.get(
            "/calls",
            headers={"Authorization": f"Bearer {admin_token}"},
            params={"campaign_id": seed["campaign_id"]},
        )
        assert resp.status_code == 200
        assert len(resp.json()) == 5

    async def test_analyst_can_list_own_campaign_calls(self, client, seed, analyst_token):
        """Analyst (read-only) can fetch calls — they are only blocked from writes."""
        resp = await client.get(
            "/calls",
            headers={"Authorization": f"Bearer {analyst_token}"},
            params={"campaign_id": seed["campaign_id"]},
        )
        assert resp.status_code == 200

    async def test_other_org_returns_403(self, client, seed, other_token):
        """A user from a different org cannot list calls for another org's campaign."""
        resp = await client.get(
            "/calls",
            headers={"Authorization": f"Bearer {other_token}"},
            params={"campaign_id": seed["campaign_id"]},
        )
        assert resp.status_code == 403

    async def test_missing_campaign_id_returns_422(self, client, client_token):
        """campaign_id is required — omitting it returns 422."""
        resp = await client.get(
            "/calls",
            headers={"Authorization": f"Bearer {client_token}"},
        )
        assert resp.status_code == 422

    async def test_nonexistent_campaign_returns_404(self, client, client_token):
        """A valid UUID that matches no campaign returns 404."""
        fake_id = "00000000-0000-0000-0000-000000000000"
        resp = await client.get(
            "/calls",
            headers={"Authorization": f"Bearer {client_token}"},
            params={"campaign_id": fake_id},
        )
        assert resp.status_code == 404


class TestListCallsResponseShape:
    """Response structure — all fields the frontend call log table needs must be present."""

    async def test_response_is_a_list(self, client, seed, client_token):
        """Endpoint returns a JSON array, not an object."""
        resp = await client.get(
            "/calls",
            headers={"Authorization": f"Bearer {client_token}"},
            params={"campaign_id": seed["campaign_id"]},
        )
        assert resp.status_code == 200
        assert isinstance(resp.json(), list)

    async def test_call_item_has_required_fields(self, client, seed, client_token):
        """Each call item includes all fields used by the call log table."""
        resp = await client.get(
            "/calls",
            headers={"Authorization": f"Bearer {client_token}"},
            params={"campaign_id": seed["campaign_id"]},
        )
        # Check first item has all fields the frontend CallLog table reads
        item = resp.json()[0]
        required_fields = [
            "id", "contact_name", "phone_number", "status",
            "outcome", "duration_seconds", "cost_usd", "sentiment",
            "lead_score", "called_at",
        ]
        for field in required_fields:
            assert field in item, f"Missing field: {field}"

    async def test_interested_call_has_lead_score(self, client, seed, client_token):
        """An interested call (Alice, lead_score=9) has a numeric lead_score."""
        resp = await client.get(
            "/calls",
            headers={"Authorization": f"Bearer {client_token}"},
            params={"campaign_id": seed["campaign_id"], "outcome": "interested"},
        )
        items = resp.json()
        # At least one interested call must have a non-null lead_score
        scores = [c["lead_score"] for c in items if c["lead_score"] is not None]
        assert len(scores) > 0

    async def test_unanswered_call_has_null_duration(self, client, seed, client_token):
        """An unanswered call (David) has null duration_seconds and null sentiment."""
        resp = await client.get(
            "/calls",
            headers={"Authorization": f"Bearer {client_token}"},
            params={"campaign_id": seed["campaign_id"], "outcome": "unanswered"},
        )
        items = resp.json()
        assert len(items) == 1
        david = items[0]
        # Unanswered calls have no duration or sentiment data
        assert david["duration_seconds"] is None
        assert david["sentiment"] is None


class TestListCallsFiltering:
    """Outcome and search filters — only matching calls should be returned."""

    async def test_outcome_filter_interested(self, client, seed, client_token):
        """outcome=interested returns only interested calls (2 in seed: Alice + Eve)."""
        resp = await client.get(
            "/calls",
            headers={"Authorization": f"Bearer {client_token}"},
            params={"campaign_id": seed["campaign_id"], "outcome": "interested"},
        )
        assert resp.status_code == 200
        calls = resp.json()
        assert len(calls) == 2
        # Every returned call must have the requested outcome
        for c in calls:
            assert c["outcome"] == "interested"

    async def test_outcome_filter_not_interested(self, client, seed, client_token):
        """outcome=not_interested returns only not_interested calls (1 in seed: Bob)."""
        resp = await client.get(
            "/calls",
            headers={"Authorization": f"Bearer {client_token}"},
            params={"campaign_id": seed["campaign_id"], "outcome": "not_interested"},
        )
        assert resp.status_code == 200
        calls = resp.json()
        assert len(calls) == 1
        assert calls[0]["outcome"] == "not_interested"

    async def test_outcome_filter_unanswered(self, client, seed, client_token):
        """outcome=unanswered returns only unanswered calls (1 in seed: David)."""
        resp = await client.get(
            "/calls",
            headers={"Authorization": f"Bearer {client_token}"},
            params={"campaign_id": seed["campaign_id"], "outcome": "unanswered"},
        )
        assert resp.status_code == 200
        assert len(resp.json()) == 1

    async def test_outcome_filter_no_matches_returns_empty(self, client, seed, client_token):
        """An outcome with no matching calls returns an empty list, not a 404."""
        resp = await client.get(
            "/calls",
            headers={"Authorization": f"Bearer {client_token}"},
            params={"campaign_id": seed["campaign_id"], "outcome": "transferred"},
        )
        assert resp.status_code == 200
        assert resp.json() == []

    async def test_search_by_exact_first_name(self, client, seed, client_token):
        """search=Alice returns only calls where contact_name contains 'Alice'."""
        resp = await client.get(
            "/calls",
            headers={"Authorization": f"Bearer {client_token}"},
            params={"campaign_id": seed["campaign_id"], "search": "Alice"},
        )
        assert resp.status_code == 200
        calls = resp.json()
        assert len(calls) == 1
        assert "Alice" in calls[0]["contact_name"]

    async def test_search_is_case_insensitive(self, client, seed, client_token):
        """Search is case-insensitive — 'alice' matches 'Alice Auma'."""
        resp = await client.get(
            "/calls",
            headers={"Authorization": f"Bearer {client_token}"},
            params={"campaign_id": seed["campaign_id"], "search": "alice"},
        )
        assert resp.status_code == 200
        assert len(resp.json()) == 1

    async def test_search_no_match_returns_empty(self, client, seed, client_token):
        """A search term that matches nobody returns an empty list."""
        resp = await client.get(
            "/calls",
            headers={"Authorization": f"Bearer {client_token}"},
            params={"campaign_id": seed["campaign_id"], "search": "zzznomatch"},
        )
        assert resp.status_code == 200
        assert resp.json() == []

    async def test_outcome_and_search_combined(self, client, seed, client_token):
        """outcome and search can be combined — only calls matching both are returned."""
        resp = await client.get(
            "/calls",
            headers={"Authorization": f"Bearer {client_token}"},
            params={
                "campaign_id": seed["campaign_id"],
                "outcome": "interested",
                "search": "Eve",
            },
        )
        assert resp.status_code == 200
        calls = resp.json()
        assert len(calls) == 1
        assert calls[0]["outcome"] == "interested"
        assert "Eve" in calls[0]["contact_name"]


class TestListCallsPagination:
    """Pagination — page and per_page control how many results are returned."""

    async def test_per_page_limits_results(self, client, seed, client_token):
        """per_page=2 returns only 2 calls even though 5 exist."""
        resp = await client.get(
            "/calls",
            headers={"Authorization": f"Bearer {client_token}"},
            params={"campaign_id": seed["campaign_id"], "per_page": 2},
        )
        assert resp.status_code == 200
        assert len(resp.json()) == 2

    async def test_page_2_returns_remaining_calls(self, client, seed, client_token):
        """With per_page=3, page=2 returns the remaining 2 calls (5 total)."""
        resp = await client.get(
            "/calls",
            headers={"Authorization": f"Bearer {client_token}"},
            params={"campaign_id": seed["campaign_id"], "per_page": 3, "page": 2},
        )
        assert resp.status_code == 200
        assert len(resp.json()) == 2

    async def test_page_beyond_results_returns_empty(self, client, seed, client_token):
        """Requesting a page that has no data returns an empty list."""
        resp = await client.get(
            "/calls",
            headers={"Authorization": f"Bearer {client_token}"},
            params={"campaign_id": seed["campaign_id"], "per_page": 10, "page": 99},
        )
        assert resp.status_code == 200
        assert resp.json() == []

    async def test_per_page_zero_returns_422(self, client, seed, client_token):
        """per_page=0 violates the ge=1 constraint and returns 422."""
        resp = await client.get(
            "/calls",
            headers={"Authorization": f"Bearer {client_token}"},
            params={"campaign_id": seed["campaign_id"], "per_page": 0},
        )
        assert resp.status_code == 422

    async def test_per_page_above_max_returns_422(self, client, seed, client_token):
        """per_page=101 violates the le=100 constraint and returns 422."""
        resp = await client.get(
            "/calls",
            headers={"Authorization": f"Bearer {client_token}"},
            params={"campaign_id": seed["campaign_id"], "per_page": 101},
        )
        assert resp.status_code == 422

    async def test_default_pagination_returns_all_seed_calls(self, client, seed, client_token):
        """Default page=1 per_page=20 returns all 5 seeded calls at once."""
        resp = await client.get(
            "/calls",
            headers={"Authorization": f"Bearer {client_token}"},
            params={"campaign_id": seed["campaign_id"]},
        )
        assert resp.status_code == 200
        assert len(resp.json()) == 5
