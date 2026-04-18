# Claude Code Prompt — Octech Voice Platform POC

## Context: What You Are Building and Why

You are building a demonstration platform for Octech, an AI voice agent company.
The purpose is to show Housing Finance Bank Uganda (HFB) what their data will look
like after a real AI voice campaign runs. This needs to be fully deployed and working
by Friday.

This is a smaller, faster version of a larger platform described in
`octech_platform_spec.md`. You are NOT building the full platform today.
You are building a demonstration dashboard that:

1. Shows a seeded 5,000-call HFB Home Ownership Mortgage campaign with realistic data
2. Has multi-org login (Octech admin sees everything; HFB sees only HFB data)
3. Displays campaign analytics, lead intelligence, transcripts, and sentiment

**After this POC is approved by the client, the full platform (octech_platform_spec.md)
will be built on top of this foundation. Every architectural decision here should be
compatible with the full spec. No throwaway code.**

## The Specification

Read `octech_poc_spec.md` in full before writing any code. It contains:
- Complete repository structure
- Full database schema (SQL)
- All API endpoints with request/response shapes
- Seed data specification (5,000 calls, distribution, Ugandan names, transcripts)
- Frontend page-by-page wireframes
- Deployment instructions
- Day-by-day build plan

## Build Order — Follow This Exactly

### Step 1: Database (do this first, nothing else works without it)
1. Create the schema from the spec — run it in Supabase SQL editor
2. Add indexes: `organisation_id`, `campaign_id`, `outcome`, `status`
3. Verify all tables exist before moving on

### Step 2: Backend foundation
1. `backend/app/config.py` — settings from env vars
2. `backend/app/database.py` — async SQLAlchemy engine + session
3. `backend/app/models.py` — all SQLAlchemy ORM models
4. `backend/app/auth.py` — hash_password, verify_password, create_token, decode_token
5. `backend/app/dependencies.py` — get_current_user, require_octech_admin
6. `backend/app/main.py` — FastAPI app, CORS, router registration, /health

### Step 3: Routers
Build in this order (each depends on the previous):
1. `routers/auth.py` — POST /auth/login only
2. `routers/organisations.py` — GET /orgs (admin only)
3. `routers/campaigns.py` — GET /campaigns, GET /campaigns/{id}
4. `routers/analytics.py` — GET /analytics/campaigns/{id}/summary, /leads, /calls, /calls/{id}/transcript

### Step 4: Seed script
`seed/seed_demo.py` — creates all orgs, users, campaign, and 5,000 calls.
This is critical for the demo. The data must be realistic:
- Ugandan names from the name pools in the spec
- Uganda phone numbers (0701XXXXXXX format)
- Realistic transcripts for each outcome type
- Correct distribution: 55% unanswered, 12% interested, 22% not interested, etc.
- Lead scores 6-10 for interested calls
- Sentiment labels for answered calls
- Top questions pre-computed and stored

Run this script and verify the data looks right in Supabase before building the frontend.

### Step 5: Frontend
Build in this order:
1. Next.js project setup with Tailwind + shadcn/ui
2. Login page + Zustand auth store + middleware (route protection)
3. Dashboard layout (sidebar + topbar) — with role-aware navigation
4. Overview page (stat cards + outcome chart + top questions chart)
5. Campaign detail page (stats + cost breakdown + calls table)
6. Leads page (table with lead scores)
7. Transcripts page (searchable + slide-out viewer)
8. Admin panel page (Octech-only: all orgs table)

### Step 6: Deploy
1. Backend → Railway (Dockerfile in /backend)
2. Frontend → Vercel (root /frontend)
3. Database → Supabase (already set up in Step 1)
4. Run seed script on production database
5. Test all 4 demo logins end to end

## Non-Negotiable Requirements

### Auth and access control
- HFB users MUST only see HFB data. Never return another org's data to a client user.
- Filter EVERY query by `organisation_id` from the JWT token.
- The admin panel route (`/dashboard/admin`) must be hidden and blocked for non-admin org users.
- Octech admin CAN see all orgs and all campaigns without a filter.

### Data quality
- The seed data must look real. Use Ugandan names. Use Uganda phone numbers.
- Transcripts must read naturally — use the templates in the spec.
- The 5,000-call distribution must match the spec percentages within ±5%.
- Lead scores must only exist on `interested` outcome calls.
- Sentiment must only exist on answered calls (not unanswered).

### Performance
- All list endpoints must be paginated (page + per_page, default 20).
- Add database indexes before running the seed — queries on 5,000 rows will be slow without them.
- The analytics summary endpoint should run in under 500ms on Supabase free tier.

### Frontend polish
- The transcript slide-out panel is the most important UI element — make it look great.
  Conversation-bubble style, speaker differentiated, timestamp on each turn.
- Outcome badges must be color-coded consistently: green=interested, red=not interested,
  amber=callback, blue=transferred, grey=opted_out.
- Sentiment displayed as emoji + label: 😊 Positive, 😐 Neutral, 😞 Negative.
- Lead score as a colored badge (see spec for color thresholds).
- The cost breakdown table on the campaign detail page must show the math clearly.

## Demo Credentials (seed exactly these)

| Login | Password | Access |
|---|---|---|
| admin@octech.ai | Octech2026! | Octech admin — sees everything |
| cx@hfb.co.ug | HFB2026! | HFB — sees only HFB data |
| analyst@hfb.co.ug | HFBAnalyst2026! | HFB read-only |
| admin@stanbic.co.ug | Stanbic2026! | Stanbic — empty org |

## What Done Looks Like

The demo is ready when:
- [ ] All 4 logins work
- [ ] HFB login shows 5,000-call campaign with full analytics
- [ ] Octech admin login shows admin panel with 3 orgs
- [ ] Stanbic login shows empty state (no campaigns)
- [ ] Campaign detail page shows outcome chart + cost breakdown + calls table
- [ ] Leads page shows 600 interested customers with lead scores
- [ ] Transcript search works — type a name and find their call
- [ ] Slide-out transcript viewer shows full conversation
- [ ] Deployed at a public URL (not localhost)
- [ ] Tested on both Chrome and mobile browser

## Relationship to the Full Platform

This POC is Step 0 of the full Octech platform. The full spec is in `octech_platform_spec.md`.

Key differences between POC and full platform:
- **POC:** No live calling. Data is seeded/injected manually.
- **Full:** Vapi integration, CSV upload, Celery queue, real-time campaign execution.

- **POC:** Simple org-level filtering in application code (no RLS).
- **Full:** PostgreSQL Row Level Security enforced at the database layer.

- **POC:** All models in one file (`models.py`) for speed.
- **Full:** Separate files per model, full migration history with Alembic.

- **POC:** JWT token stored in localStorage.
- **Full:** Access token in memory, refresh token in httpOnly cookie.

When the client approves the full build, the backend models, router structure, and
authentication patterns from this POC carry forward directly. The main additions will
be the calling infrastructure (Vapi adapter, Celery, webhooks) and hardened security.

## If You Get Stuck

1. The spec (`octech_poc_spec.md`) answers most questions — read it again.
2. If a page layout is unclear, prioritise clarity over beauty. Tables are fine.
3. If an API is slow, add an index and a 20-row default limit.
4. If the seed script fails, check the database schema matches the models exactly.
5. Never skip the seed script verification step — the whole demo depends on this data.

---

Start with Step 1 (database schema). Confirm it is done before proceeding.
