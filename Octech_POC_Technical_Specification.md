# Octech Voice Platform — POC Technical Specification
# Build target: 2 days | Deploy: Vercel (frontend) + Railway (backend) + Supabase (database)
# Purpose: Demo-ready platform for HFB presentation Sunday

---

## What This Is

A demonstration platform showing HFB what the full Octech AI Voice Platform will look like
when a real campaign runs. It has:

- Multi-org admin panel (Octech sees all orgs and campaigns)
- Org-level login (HFB logs in and sees only HFB data)
- A seeded dummy campaign: 5,000 customers called for HFB Home Ownership Mortgage
- Full analytics dashboard populated with realistic data
- No live calling yet — data is seeded/injected manually

This is intentionally smaller than the full platform spec. The full platform builds on top
of this. Everything built here is reused — no throwaway code.

---

## Tech Stack

| Layer          | Technology          | Why                                      |
|----------------|---------------------|------------------------------------------|
| Backend        | Python / FastAPI    | Same as full spec — continuity           |
| Database       | PostgreSQL (Supabase) | Free tier, RLS, real-time ready        |
| Frontend       | Next.js 14 + TypeScript | App Router, Vercel deploy in minutes |
| Styling        | Tailwind CSS + shadcn/ui | Fast, professional dashboard look    |
| Charts         | Recharts            | Campaign outcome visualisations          |
| Auth           | JWT (python-jose)   | Simple, stateless                        |
| Deploy backend | Railway             | One-click deploy from GitHub             |
| Deploy frontend| Vercel              | Automatic from GitHub push               |

---

## Repository Structure

```
octech-poc/
├── backend/
│   ├── app/
│   │   ├── main.py
│   │   ├── config.py
│   │   ├── database.py
│   │   ├── models.py          # All SQLAlchemy models in one file (POC simplification)
│   │   ├── schemas.py         # All Pydantic schemas
│   │   ├── auth.py            # JWT utilities
│   │   ├── dependencies.py    # FastAPI dependencies
│   │   └── routers/
│   │       ├── auth.py
│   │       ├── organisations.py
│   │       ├── campaigns.py
│   │       ├── calls.py
│   │       └── analytics.py
│   ├── seed/
│   │   └── seed_demo.py       # Seeds HFB campaign with 5,000 calls
│   ├── requirements.txt
│   ├── Dockerfile
│   └── railway.toml
│
├── frontend/
│   ├── app/
│   │   ├── layout.tsx
│   │   ├── page.tsx           # Redirect to /login or /dashboard
│   │   ├── login/
│   │   │   └── page.tsx
│   │   ├── dashboard/
│   │   │   ├── layout.tsx     # Sidebar + topbar
│   │   │   ├── page.tsx       # Overview / home
│   │   │   ├── campaigns/
│   │   │   │   ├── page.tsx   # Campaign list
│   │   │   │   └── [id]/
│   │   │   │       └── page.tsx  # Campaign detail + analytics
│   │   │   ├── leads/
│   │   │   │   └── page.tsx   # Interested customers table
│   │   │   ├── transcripts/
│   │   │   │   └── page.tsx   # Searchable transcript list
│   │   │   └── admin/
│   │   │       └── page.tsx   # Octech admin: all orgs + campaigns
│   │   └── api/
│   │       └── [...path]/
│   │           └── route.ts   # Proxy to backend
│   ├── components/
│   │   ├── ui/                # shadcn components
│   │   ├── OutcomeChart.tsx
│   │   ├── LeadsTable.tsx
│   │   ├── CallsTable.tsx
│   │   ├── SentimentCard.tsx
│   │   ├── StatCard.tsx
│   │   └── Sidebar.tsx
│   ├── lib/
│   │   ├── api.ts
│   │   └── auth.ts
│   └── middleware.ts           # Route protection
│
└── .env.example
```

---

## Database Schema

```sql
-- ORGANISATIONS
CREATE TABLE organisations (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    name VARCHAR(255) NOT NULL,
    slug VARCHAR(100) UNIQUE NOT NULL,
    role VARCHAR(50) DEFAULT 'client',  -- 'admin' for Octech, 'client' for banks
    created_at TIMESTAMPTZ DEFAULT NOW()
);

-- USERS
CREATE TABLE users (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    organisation_id UUID NOT NULL REFERENCES organisations(id),
    email VARCHAR(255) UNIQUE NOT NULL,
    password_hash VARCHAR(255) NOT NULL,
    full_name VARCHAR(255),
    role VARCHAR(50) DEFAULT 'admin',  -- org-level role: admin, analyst
    created_at TIMESTAMPTZ DEFAULT NOW()
);

-- CAMPAIGNS
CREATE TABLE campaigns (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    organisation_id UUID NOT NULL REFERENCES organisations(id),
    name VARCHAR(255) NOT NULL,
    product VARCHAR(255),
    description TEXT,
    status VARCHAR(50) DEFAULT 'completed',
    total_contacts INTEGER DEFAULT 0,
    started_at TIMESTAMPTZ,
    completed_at TIMESTAMPTZ,
    created_at TIMESTAMPTZ DEFAULT NOW()
);

-- CALLS
CREATE TABLE calls (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    organisation_id UUID NOT NULL REFERENCES organisations(id),
    campaign_id UUID NOT NULL REFERENCES campaigns(id),
    contact_name VARCHAR(255),
    phone_number VARCHAR(50),
    status VARCHAR(50),      -- answered, unanswered
    outcome VARCHAR(100),    -- interested, not_interested, callback, transferred, opted_out
    duration_seconds INTEGER,
    cost_usd FLOAT,
    transcript JSONB,        -- [{speaker, text, timestamp}]
    summary TEXT,
    sentiment VARCHAR(50),   -- positive, neutral, negative
    lead_score INTEGER,      -- 1-10, only for interested outcomes
    called_at TIMESTAMPTZ,
    created_at TIMESTAMPTZ DEFAULT NOW()
);
```

**Note:** No RLS for POC (Supabase free tier + JWT org filtering at application layer is sufficient for demo).
Full RLS is in the production spec.

---

## Backend Implementation

### main.py
```python
from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from app.routers import auth, organisations, campaigns, calls, analytics

app = FastAPI(title="Octech Voice Platform", version="0.1.0")

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],  # Tighten for production
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

app.include_router(auth.router, prefix="/auth", tags=["auth"])
app.include_router(organisations.router, prefix="/orgs", tags=["orgs"])
app.include_router(campaigns.router, prefix="/campaigns", tags=["campaigns"])
app.include_router(calls.router, prefix="/calls", tags=["calls"])
app.include_router(analytics.router, prefix="/analytics", tags=["analytics"])

@app.get("/health")
def health():
    return {"status": "ok"}
```

### auth.py — JWT utilities
```python
from datetime import datetime, timedelta
from jose import jwt, JWTError
from passlib.context import CryptContext
from app.config import settings

pwd_context = CryptContext(schemes=["bcrypt"])

def hash_password(password: str) -> str:
    return pwd_context.hash(password)

def verify_password(plain: str, hashed: str) -> bool:
    return pwd_context.verify(plain, hashed)

def create_token(user_id: str, org_id: str, org_role: str, user_role: str) -> str:
    payload = {
        "sub": user_id,
        "org_id": org_id,
        "org_role": org_role,   # 'admin' = Octech, 'client' = bank
        "user_role": user_role,
        "exp": datetime.utcnow() + timedelta(hours=24)
    }
    return jwt.encode(payload, settings.SECRET_KEY, algorithm="HS256")

def decode_token(token: str) -> dict:
    return jwt.decode(token, settings.SECRET_KEY, algorithms=["HS256"])
```

### dependencies.py
```python
from fastapi import Depends, HTTPException, Header
from app.auth import decode_token
from app.database import get_db
from sqlalchemy.ext.asyncio import AsyncSession

async def get_current_user(authorization: str = Header(...)):
    try:
        token = authorization.replace("Bearer ", "")
        payload = decode_token(token)
        return payload
    except Exception:
        raise HTTPException(401, "Invalid token")

async def require_octech_admin(user=Depends(get_current_user)):
    if user["org_role"] != "admin":
        raise HTTPException(403, "Octech admin only")
    return user
```

### routers/auth.py
```python
POST /auth/login
  body: {email, password}
  returns: {access_token, user: {id, email, full_name, org_id, org_role, org_name}}
```

### routers/campaigns.py
```python
GET /campaigns
  # If org_role == 'admin': return all campaigns across all orgs
  # If org_role == 'client': return only campaigns for user's org
  returns: [{id, name, product, status, total_contacts, calls_answered,
             calls_unanswered, total_cost, started_at, completed_at, org_name}]

GET /campaigns/{id}
  # Client users can only access their own org's campaigns
  returns: full campaign detail including aggregate stats
```

### routers/analytics.py
```python
GET /analytics/campaigns/{id}/summary
  returns: {
    total_contacts, answered, unanswered, answer_rate,
    outcomes: {interested, not_interested, callback, transferred, opted_out},
    total_cost, cost_per_answered, avg_duration_seconds,
    top_questions: [{question, count}],
    sentiment_breakdown: {positive, neutral, negative}
  }

GET /analytics/campaigns/{id}/leads
  # Interested customers only, sorted by lead_score desc
  ?page=1&per_page=20&search=
  returns: [{id, contact_name, phone_number, summary, lead_score, called_at, transcript_preview}]

GET /analytics/campaigns/{id}/calls
  # All calls, filterable by outcome
  ?outcome=&search=&page=1&per_page=20
  returns: [{id, contact_name, phone_number, status, outcome, duration_seconds,
             cost_usd, sentiment, called_at}]

GET /analytics/calls/{id}/transcript
  returns: {call_id, contact_name, outcome, sentiment, summary,
            transcript: [{speaker, text, timestamp}]}
```

---

## Seed Data — HFB Home Ownership Mortgage Campaign

**File:** `backend/seed/seed_demo.py`

This script creates all demo data. Run once after database setup.

### What it creates:

**Organisations:**
- `octech` (role: admin) — Octech internal
- `hfb` (role: client) — Housing Finance Bank Uganda
- `stanbic` (role: client) — Stanbic Bank Uganda (empty, for admin panel demo)

**Users:**
- `admin@octech.ai` / `Octech2026!` — Octech super admin
- `cx@hfb.co.ug` / `HFB2026!` — HFB Customer Experience head
- `analyst@hfb.co.ug` / `HFBAnalyst2026!` — HFB analyst
- `admin@stanbic.co.ug` / `Stanbic2026!` — Stanbic admin (no campaigns)

**Campaign:** "Home Ownership Mortgage — Q1 2026 Outreach"
- Organisation: HFB
- Product: Home Ownership Mortgage
- Total contacts: 5,000
- Status: completed
- Started: 3 weeks ago, completed 3 weeks ago

**5,000 call records with the following distribution:**

```python
OUTCOME_DISTRIBUTION = {
    "unanswered":       0.55,   # 2,750 calls — no answer
    "not_interested":   0.22,   # 1,100 calls — declined
    "interested":       0.12,   # 600 calls — expressed interest
    "callback":         0.06,   # 300 calls — asked for callback
    "transferred":      0.03,   # 150 calls — transferred to agent
    "opted_out":        0.02,   # 100 calls — requested no more calls
}

SENTIMENT_DISTRIBUTION = {  # only for answered calls (2,250)
    "positive":  0.35,
    "neutral":   0.45,
    "negative":  0.20,
}

LEAD_SCORES = {  # only for interested calls (600)
    # Random integer 6-10 weighted toward 7-8
}
```

**Transcript generation for answered calls:**

Generate realistic transcripts using these templates.

For INTERESTED calls (600):
```
Maya: Good morning, may I please speak with {name}?
Customer: Yes, speaking.
Maya: My name is Maya calling on behalf of Housing Finance Bank Uganda.
  I'm reaching out about our Home Ownership Mortgage — a product designed
  to help Ugandans purchase or build their dream home with competitive rates
  and flexible repayment terms. Is this a good time to talk?
Customer: {varies: Yes sure / I have a few minutes / Go ahead}
Maya: Wonderful. Our Home Ownership Mortgage offers up to UGX 800 million
  at 18% per annum on a reducing balance, with repayment periods of up to
  20 years. We require a 20% down payment and the property is used as
  collateral. Does this sound like something that could work for you?
Customer: {varies: That sounds interesting / How much can I get? /
           What are the requirements? / I've been thinking of buying land}
Maya: {Responds to question}... Would you like one of our mortgage advisors
  to call you back with more details and guide you through the application?
Customer: Yes, that would be good. / Please do. / Yes call me back.
Maya: Excellent. I will arrange for an advisor to reach you within 24 hours.
  Thank you for your time, {name}. Have a wonderful day.
```

For NOT_INTERESTED calls (1,100):
```
Maya: Good morning, may I please speak with {name}?
Customer: Yes.
Maya: My name is Maya calling on behalf of Housing Finance Bank Uganda
  about our Home Ownership Mortgage product...
Customer: {varies: I'm not interested right now / I already have a mortgage /
           I don't need a loan / I'm not looking to buy property / Not now}
Maya: I completely understand. Thank you for your time, {name}.
  If you change your mind, please don't hesitate to visit any HFB branch.
  Have a great day.
```

For CALLBACK calls (300):
```
...
Customer: Can you call me later? I'm in a meeting now.
Maya: Of course. When would be a good time to reach you?
Customer: Try me tomorrow afternoon. / Call me next week. / Friday morning.
Maya: Noted. I will arrange for a callback at that time. Thank you, {name}.
```

**Top questions from transcripts (pre-computed for analytics):**
```python
TOP_QUESTIONS = [
    ("What is the minimum down payment required?", 187),
    ("What are the monthly repayment amounts for 50 million?", 143),
    ("Can I use my salary as proof of income?", 98),
    ("What documents do I need to apply?", 87),
    ("Is the interest rate fixed or variable?", 76),
    ("Can I repay early without a penalty?", 65),
    ("What is the maximum loan amount I can get?", 54),
    ("Do I need to be an existing HFB customer?", 43),
    ("Can I use the mortgage to buy land and build?", 38),
    ("How long does the approval process take?", 32),
]
```

**Ugandan names to use for contacts** (generate randomly from these pools):
```python
FIRST_NAMES = ["Moses", "Sarah", "David", "Grace", "Joseph", "Mary",
               "Samuel", "Esther", "Daniel", "Ruth", "Emmanuel", "Lydia",
               "Patrick", "Joyce", "Robert", "Patience", "George", "Doreen",
               "Michael", "Agnes", "Richard", "Phiona", "Charles", "Harriet"]

LAST_NAMES = ["Mugisha", "Nakamya", "Ssekandi", "Namazzi", "Okello",
              "Akello", "Tumwesige", "Namukasa", "Byaruhanga", "Nakirya",
              "Ssebagala", "Namubiru", "Kasozi", "Nalwoga", "Mwesige",
              "Nantume", "Kizito", "Nabukenya", "Lubega", "Nakayiza"]

PHONE_PREFIXES = ["0701", "0702", "0703", "0705", "0706", "0772",
                  "0782", "0752", "0756", "0757"]
```

---

## Frontend Implementation

### Color scheme and design
- Primary: `#1B4F72` (NAVY — matches all proposals)
- Accent: `#148F77` (TEAL)
- Success: `#1E8449` (GREEN)
- Warning: `#7D6608` (AMBER)
- Danger: `#922B21` (RED)
- Background: white with `#F4F6F7` cards
- All stat cards white with colored left border accent

### Sidebar navigation

For HFB users:
```
[Octech Logo]
─────────────
Overview
Campaigns
Leads
Transcripts
─────────────
Settings
```

For Octech admin:
```
[Octech Logo]
─────────────
Overview
Campaigns
Leads
Transcripts
─────────────
Admin Panel   ← only visible to org_role === 'admin'
─────────────
Settings
```

### Page: /dashboard (Overview)

```
┌─────────────────────────────────────────────────────┐
│  Good morning, [name]    [org name badge]            │
└─────────────────────────────────────────────────────┘

[Total Called: 5,000] [Answered: 2,250] [Interested: 600] [Total Cost: $X]

[Outcome Breakdown Chart — Doughnut]   [Top Questions — Horizontal Bar Chart]

[Recent Campaigns Table — last 3 rows]
```

### Page: /dashboard/campaigns/[id] (Campaign Detail)

```
┌─────────────────────────────────────────────────────┐
│  Home Ownership Mortgage — Q1 2026 Outreach          │
│  Status: Completed  |  5,000 customers  |  $X cost   │
└─────────────────────────────────────────────────────┘

[Called: 5,000]  [Answered: 2,250 (45%)]  [Unanswered: 2,750 (55%)]
[Interested: 600] [Not Interested: 1,100] [Callback: 300]

[Outcome Doughnut Chart]          [Sentiment Breakdown: Positive/Neutral/Negative]

[Cost Breakdown Table]
  Connected calls: 2,250 × 5min × $0.15 = $X
  Unanswered:      2,750 × $0.04        = $X
  Total:                                   $X

[Tabs: All Calls | Interested Leads | Transcripts]
```

### Page: /dashboard/leads (Leads Table)

Columns: Name | Phone | Lead Score (1-10 badge) | Summary | Called At | View Transcript

Lead score badge colors:
- 9-10: green
- 7-8: teal
- 5-6: amber
- Below 5: grey

### Page: /dashboard/transcripts (Transcript Browser)

- Search bar: search by name, phone, or keyword in transcript
- Filter by outcome
- Table: Name | Outcome badge | Sentiment emoji | Duration | Date | View button
- Click View → slide-out panel showing full transcript conversation-style

Transcript display format:
```
[Maya]   09:14:32
Good morning, may I please speak with Moses Mugisha?

[Moses Mugisha]   09:14:36
Yes, speaking.

[Maya]   09:14:38
My name is Maya calling on behalf of Housing Finance Bank Uganda...
```

### Page: /dashboard/admin (Octech Admin Panel — admin org only)

```
┌─────────────────────────────────────────────────────┐
│  ADMIN PANEL — All Organisations                     │
└─────────────────────────────────────────────────────┘

[Total Orgs: 3] [Total Campaigns: 1] [Total Calls: 5,000] [Total Revenue: $X]

Organisations Table:
Name         | Type   | Campaigns | Total Calls | Status
Housing Finance Bank | Client | 1 | 5,000 | Active
Stanbic Bank | Client | 0 | 0 | Active
Octech       | Admin  | — | — | —

Click org row → see org's campaigns and user list
```

---

## Authentication Flow

### Login page behavior:
1. User enters email + password
2. POST /auth/login
3. On success: store token in localStorage (POC simplification — use httpOnly cookies in production)
4. Store user object in Zustand store
5. Redirect to /dashboard

### Route protection (middleware.ts):
```typescript
// If no token → redirect to /login
// If token + trying to access /dashboard/admin + not octech admin → redirect to /dashboard
```

### Multi-org display:
- HFB login: sees only HFB campaigns, HFB calls, HFB leads
- Octech admin login: sees admin panel, can see all orgs
- Both use same frontend codebase — sidebar and pages check `user.org_role`

---

## Environment Variables

```bash
# Backend
DATABASE_URL=postgresql+asyncpg://...
SECRET_KEY=your-64-char-secret-key
ALLOWED_ORIGINS=https://your-vercel-app.vercel.app,http://localhost:3000

# Frontend
NEXT_PUBLIC_API_URL=https://your-railway-app.railway.app
```

---

## Deployment

### Backend — Railway
1. Create Railway project
2. Add PostgreSQL plugin (or use Supabase URL)
3. Connect GitHub repo, set root to `/backend`
4. Add environment variables
5. Deploy — Railway auto-detects Dockerfile
6. Run seed script: `railway run python seed/seed_demo.py`

### Frontend — Vercel
1. Import GitHub repo to Vercel
2. Set root to `/frontend`
3. Add `NEXT_PUBLIC_API_URL` environment variable
4. Deploy — auto-detected as Next.js

### Database — Supabase
1. Create new Supabase project (free tier)
2. Run schema SQL from this spec in Supabase SQL editor
3. Copy connection string to Railway env var

---

## Demo Credentials (seed these)

| User | Email | Password | What they see |
|---|---|---|---|
| Octech Admin | admin@octech.ai | Octech2026! | All orgs, admin panel |
| HFB CX Head | cx@hfb.co.ug | HFB2026! | HFB campaigns only |
| HFB Analyst | analyst@hfb.co.ug | HFBAnalyst2026! | HFB read-only |
| Stanbic Admin | admin@stanbic.co.ug | Stanbic2026! | Empty Stanbic org |

---

## Day-by-Day Build Plan

### Day 1 (Thursday) — Backend + Database + Seed

**Morning (3 hours):**
- [ ] Create Supabase project, run schema SQL
- [ ] Create Railway project, set up repo
- [ ] Build `backend/app/main.py`, `config.py`, `database.py`, `models.py`
- [ ] Build `auth.py` and `dependencies.py`

**Afternoon (3 hours):**
- [ ] Build all 5 routers (auth, orgs, campaigns, calls, analytics)
- [ ] Write seed script
- [ ] Run seed script, verify data in Supabase
- [ ] Test all API endpoints with curl or Insomnia
- [ ] Deploy backend to Railway, confirm health endpoint works

### Day 2 (Friday) — Frontend + Deploy + Polish

**Morning (3 hours):**
- [ ] Create Next.js project with shadcn/ui
- [ ] Build login page + auth store + middleware
- [ ] Build dashboard layout (sidebar + topbar)
- [ ] Build Overview page (stat cards + charts)

**Afternoon (3 hours):**
- [ ] Build Campaign Detail page (charts + cost breakdown + tabs)
- [ ] Build Leads table page
- [ ] Build Transcripts page with slide-out viewer
- [ ] Build Admin Panel page
- [ ] Deploy to Vercel, test all routes

**Evening (1 hour):**
- [ ] Test full flow as each demo user
- [ ] Fix any broken layouts on mobile/tablet
- [ ] Screenshot key pages for backup

---

## Important Notes for Build

1. **Use the seeded data as the source of truth** — no live API calls to Vapi or any provider needed for the demo.

2. **The analytics endpoints do the heavy lifting** — pre-compute all aggregates in the seed script and store them, or compute on the fly from the calls table. Either works at 5,000 records.

3. **Keep it fast** — add database indexes on `organisation_id`, `campaign_id`, `outcome` in the migration script.

4. **The transcript slide-out panel is the wow moment** — make sure it looks polished. Full-screen or wide panel, conversation bubble style, outcome badge at the top, summary below.

5. **Cost breakdown table on campaign detail is important** — HFB will want to see the numbers. Show connected calls, unanswered calls, rates, and total.

6. **Stanbic admin logs in and sees empty state** — design a good empty state for "No campaigns yet. Contact Octech to get started."

7. **This is a POC, not the full platform** — when HFB asks "can we add X feature" the answer is "yes, that is in the full platform we are building. This POC shows you what your data will look like."
