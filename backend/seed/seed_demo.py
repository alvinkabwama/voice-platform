"""
Octech POC — Demo Seed Script
Creates: 3 orgs, 4 users, 1 campaign, 5,000 calls with realistic Ugandan data.
Run from /backend directory: python seed/seed_demo.py
"""

import asyncio
import random
import uuid
from datetime import datetime, timedelta
import sys
import os

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import asyncpg
from app.auth import hash_password
from app.config import settings

# ---------------------------------------------------------------------------
# Name pools
# ---------------------------------------------------------------------------
FIRST_NAMES = [
    "Moses", "Sarah", "David", "Grace", "Joseph", "Mary",
    "Samuel", "Esther", "Daniel", "Ruth", "Emmanuel", "Lydia",
    "Patrick", "Joyce", "Robert", "Patience", "George", "Doreen",
    "Michael", "Agnes", "Richard", "Phiona", "Charles", "Harriet",
]

LAST_NAMES = [
    "Mugisha", "Nakamya", "Ssekandi", "Namazzi", "Okello",
    "Akello", "Tumwesige", "Namukasa", "Byaruhanga", "Nakirya",
    "Ssebagala", "Namubiru", "Kasozi", "Nalwoga", "Mwesige",
    "Nantume", "Kizito", "Nabukenya", "Lubega", "Nakayiza",
]

PHONE_PREFIXES = ["0701", "0702", "0703", "0705", "0706", "0772", "0782", "0752", "0756", "0757"]

# ---------------------------------------------------------------------------
# Call outcome distribution (5,000 total)
# ---------------------------------------------------------------------------
OUTCOME_COUNTS = {
    "unanswered":     2750,
    "not_interested": 1100,
    "interested":      600,
    "callback":        300,
    "transferred":     150,
    "opted_out":       100,
}

SENTIMENT_WEIGHTS = {"positive": 35, "neutral": 45, "negative": 20}

# ---------------------------------------------------------------------------
# Transcript templates
# ---------------------------------------------------------------------------
INTERESTED_RESPONSES = [
    "That sounds interesting, tell me more.",
    "I've been thinking of buying land actually.",
    "How much can I get? What are the limits?",
    "What are the requirements exactly?",
    "Yes, I've been looking at properties in Wakiso.",
    "Interesting. What is the interest rate?",
]

INTERESTED_QUESTIONS = [
    ("What is the minimum down payment required?", "You would need a 20% down payment on the property value."),
    ("What are the monthly repayment amounts for 50 million?", "For UGX 50 million over 10 years at 18%, you would pay approximately UGX 900,000 per month."),
    ("Can I use my salary as proof of income?", "Yes, a salary slip and bank statement for the last 3 months is sufficient."),
    ("What documents do I need to apply?", "You will need a national ID, salary slips, bank statements, and the land title or sale agreement."),
    ("Is the interest rate fixed or variable?", "It is on a reducing balance basis at 18% per annum."),
    ("Can I repay early without a penalty?", "Yes, HFB allows early repayment with no penalty charges."),
    ("What is the maximum loan amount I can get?", "You can borrow up to UGX 800 million depending on your income and the property value."),
    ("Do I need to be an existing HFB customer?", "No, new customers are welcome to apply directly."),
    ("Can I use the mortgage to buy land and build?", "Yes, the mortgage covers both land purchase and construction."),
    ("How long does the approval process take?", "Typically 5 to 10 working days once all documents are submitted."),
]

NOT_INTERESTED_RESPONSES = [
    "I'm not interested right now, thank you.",
    "I already have a mortgage with another bank.",
    "I don't need a loan at the moment.",
    "I'm not looking to buy property right now.",
    "Not now, maybe later.",
    "Please remove my number from your list.",
]

CALLBACK_RESPONSES = [
    "Can you call me later? I'm in a meeting.",
    "I'm driving right now, call me tomorrow.",
    "Try me this evening after 6.",
    "Call me next week Monday morning.",
    "Friday afternoon would be better for me.",
]

CALLBACK_TIMES = [
    "tomorrow afternoon",
    "this evening after 6pm",
    "next week Monday",
    "Friday morning",
    "tomorrow at 10am",
]

TRANSFERRED_REASONS = [
    "I have some complex questions, let me speak to someone directly.",
    "Can I speak to a human agent please?",
    "I want to talk to someone at the branch.",
]

OPTED_OUT_RESPONSES = [
    "Please don't call me again.",
    "Remove me from your list.",
    "I do not want to receive these calls.",
    "Stop calling this number.",
]

INTERESTED_SUMMARIES = [
    "Customer expressed strong interest in the Home Ownership Mortgage. Asked about down payment and monthly repayments. Requested advisor callback.",
    "Customer is actively looking to buy property in Wakiso. Interested in construction mortgage. Requested callback from advisor.",
    "Customer asked detailed questions about loan limits and interest rates. Expressed interest and agreed to advisor follow-up.",
    "Customer has been saving for a home and found the product appealing. Asked about documentation requirements. Agreed to callback.",
    "Customer is interested in buying land and building. Asked about construction loan option. Requested more information from advisor.",
]

NOT_INTERESTED_SUMMARIES = [
    "Customer declined. Already has a mortgage with another provider.",
    "Customer not interested at this time. May revisit in future.",
    "Customer declined. Not currently looking to purchase property.",
    "Customer not interested. Requested no further contact on this product.",
    "Customer declined politely. Cited financial constraints at the moment.",
]

CALLBACK_SUMMARIES = [
    "Customer was busy and requested a callback. Preferred time noted.",
    "Customer showed initial interest but was unavailable. Scheduled for callback.",
    "Customer asked to be called back at a specific time. Likely interested.",
]

TRANSFERRED_SUMMARIES = [
    "Customer requested to speak with a human agent. Call transferred to branch team.",
    "Customer had detailed queries beyond script scope. Transferred to relationship manager.",
]

OPTED_OUT_SUMMARIES = [
    "Customer requested removal from contact list. Opted out confirmed.",
    "Customer declined further contact. Number flagged as opted out.",
]

# ---------------------------------------------------------------------------
# Transcript builders
# ---------------------------------------------------------------------------

def make_timestamp(base: datetime, offset_seconds: int) -> str:
    t = base + timedelta(seconds=offset_seconds)
    return t.strftime("%H:%M:%S")

def build_interested_transcript(name: str, base_time: datetime) -> list:
    q, a = random.choice(INTERESTED_QUESTIONS)
    response = random.choice(INTERESTED_RESPONSES)
    turns = [
        {"speaker": "Maya", "text": f"Good morning, may I please speak with {name}?", "timestamp": make_timestamp(base_time, 0)},
        {"speaker": name, "text": "Yes, speaking.", "timestamp": make_timestamp(base_time, 4)},
        {"speaker": "Maya", "text": "My name is Maya calling on behalf of Housing Finance Bank Uganda. I'm reaching out about our Home Ownership Mortgage — a product designed to help Ugandans purchase or build their dream home with competitive rates and flexible repayment terms. Is this a good time to talk?", "timestamp": make_timestamp(base_time, 7)},
        {"speaker": name, "text": random.choice(["Yes sure.", "I have a few minutes.", "Go ahead."]), "timestamp": make_timestamp(base_time, 22)},
        {"speaker": "Maya", "text": "Wonderful. Our Home Ownership Mortgage offers up to UGX 800 million at 18% per annum on a reducing balance, with repayment periods of up to 20 years. We require a 20% down payment and the property is used as collateral. Does this sound like something that could work for you?", "timestamp": make_timestamp(base_time, 25)},
        {"speaker": name, "text": response, "timestamp": make_timestamp(base_time, 45)},
        {"speaker": "Maya", "text": f"{a} Would you like one of our mortgage advisors to call you back with more details and guide you through the application?", "timestamp": make_timestamp(base_time, 50)},
        {"speaker": name, "text": random.choice(["Yes, that would be good.", "Please do.", "Yes, call me back."]), "timestamp": make_timestamp(base_time, 75)},
        {"speaker": "Maya", "text": f"Excellent. I will arrange for an advisor to reach you within 24 hours. Thank you for your time, {name}. Have a wonderful day.", "timestamp": make_timestamp(base_time, 79)},
    ]
    return turns

def build_not_interested_transcript(name: str, base_time: datetime) -> list:
    return [
        {"speaker": "Maya", "text": f"Good morning, may I please speak with {name}?", "timestamp": make_timestamp(base_time, 0)},
        {"speaker": name, "text": "Yes.", "timestamp": make_timestamp(base_time, 4)},
        {"speaker": "Maya", "text": "My name is Maya calling on behalf of Housing Finance Bank Uganda about our Home Ownership Mortgage product — designed to help Ugandans buy or build their dream home at competitive rates.", "timestamp": make_timestamp(base_time, 6)},
        {"speaker": name, "text": random.choice(NOT_INTERESTED_RESPONSES), "timestamp": make_timestamp(base_time, 22)},
        {"speaker": "Maya", "text": f"I completely understand. Thank you for your time, {name}. If you change your mind, please don't hesitate to visit any HFB branch. Have a great day.", "timestamp": make_timestamp(base_time, 26)},
    ]

def build_callback_transcript(name: str, base_time: datetime) -> list:
    callback_time = random.choice(CALLBACK_TIMES)
    return [
        {"speaker": "Maya", "text": f"Good morning, may I please speak with {name}?", "timestamp": make_timestamp(base_time, 0)},
        {"speaker": name, "text": "Yes, speaking.", "timestamp": make_timestamp(base_time, 4)},
        {"speaker": "Maya", "text": "My name is Maya calling on behalf of Housing Finance Bank Uganda about our Home Ownership Mortgage product.", "timestamp": make_timestamp(base_time, 6)},
        {"speaker": name, "text": random.choice(CALLBACK_RESPONSES), "timestamp": make_timestamp(base_time, 18)},
        {"speaker": "Maya", "text": "Of course. When would be a good time to reach you?", "timestamp": make_timestamp(base_time, 22)},
        {"speaker": name, "text": f"Try me {callback_time}.", "timestamp": make_timestamp(base_time, 26)},
        {"speaker": "Maya", "text": f"Noted. I will arrange for a callback {callback_time}. Thank you, {name}. Have a good day.", "timestamp": make_timestamp(base_time, 30)},
    ]

def build_transferred_transcript(name: str, base_time: datetime) -> list:
    return [
        {"speaker": "Maya", "text": f"Good morning, may I please speak with {name}?", "timestamp": make_timestamp(base_time, 0)},
        {"speaker": name, "text": "Yes, that's me.", "timestamp": make_timestamp(base_time, 4)},
        {"speaker": "Maya", "text": "My name is Maya calling on behalf of Housing Finance Bank Uganda about our Home Ownership Mortgage product.", "timestamp": make_timestamp(base_time, 6)},
        {"speaker": name, "text": random.choice(TRANSFERRED_REASONS), "timestamp": make_timestamp(base_time, 20)},
        {"speaker": "Maya", "text": "Of course. Let me connect you with one of our mortgage specialists right away. Please hold.", "timestamp": make_timestamp(base_time, 24)},
    ]

def build_opted_out_transcript(name: str, base_time: datetime) -> list:
    return [
        {"speaker": "Maya", "text": f"Good morning, may I please speak with {name}?", "timestamp": make_timestamp(base_time, 0)},
        {"speaker": name, "text": "Yes.", "timestamp": make_timestamp(base_time, 3)},
        {"speaker": "Maya", "text": "My name is Maya calling on behalf of Housing Finance Bank Uganda about our Home Ownership Mortgage product.", "timestamp": make_timestamp(base_time, 5)},
        {"speaker": name, "text": random.choice(OPTED_OUT_RESPONSES), "timestamp": make_timestamp(base_time, 16)},
        {"speaker": "Maya", "text": f"I sincerely apologise for the inconvenience, {name}. I will make sure your number is removed from our contact list immediately. Have a good day.", "timestamp": make_timestamp(base_time, 20)},
    ]

# ---------------------------------------------------------------------------
# Duration + cost helpers
# ---------------------------------------------------------------------------

def call_duration(outcome: str) -> int:
    durations = {
        "interested":     (180, 300),
        "not_interested": (30, 90),
        "callback":       (40, 90),
        "transferred":    (60, 120),
        "opted_out":      (20, 45),
        "unanswered":     None,
    }
    r = durations[outcome]
    return random.randint(*r) if r else None

def call_cost(outcome: str, duration: int | None) -> float:
    if outcome == "unanswered":
        return round(0.04, 4)
    minutes = (duration or 60) / 60
    return round(minutes * 0.15, 4)

def lead_score() -> int:
    return random.choices([6, 7, 8, 9, 10], weights=[10, 30, 35, 15, 10])[0]

def pick_sentiment() -> str:
    return random.choices(
        list(SENTIMENT_WEIGHTS.keys()),
        weights=list(SENTIMENT_WEIGHTS.values())
    )[0]

# ---------------------------------------------------------------------------
# Main seed
# ---------------------------------------------------------------------------

async def seed():
    # Build raw asyncpg URL (strip SQLAlchemy dialect prefix)
    raw_url = settings.DATABASE_URL.replace("postgresql+asyncpg://", "postgresql://")

    print("Connecting to database...")
    conn = await asyncpg.connect(raw_url)

    try:
        # ----------------------------------------------------------------
        # Clear existing data (safe for repeated runs)
        # ----------------------------------------------------------------
        print("Clearing existing seed data...")
        await conn.execute("DELETE FROM calls")
        await conn.execute("DELETE FROM campaigns")
        await conn.execute("DELETE FROM users")
        await conn.execute("DELETE FROM organisations")

        # ----------------------------------------------------------------
        # Organisations
        # ----------------------------------------------------------------
        print("Creating organisations...")
        octech_id = str(uuid.uuid4())
        hfb_id = str(uuid.uuid4())
        stanbic_id = str(uuid.uuid4())

        await conn.executemany(
            """INSERT INTO organisations (id, name, slug, role, created_at)
               VALUES ($1, $2, $3, $4, NOW())""",
            [
                (octech_id,  "Octech",                    "octech",  "admin"),
                (hfb_id,     "Housing Finance Bank Uganda","hfb",     "client"),
                (stanbic_id, "Stanbic Bank Uganda",        "stanbic", "client"),
            ]
        )

        # ----------------------------------------------------------------
        # Users
        # ----------------------------------------------------------------
        print("Creating users...")
        await conn.executemany(
            """INSERT INTO users (id, organisation_id, email, password_hash, full_name, role, created_at)
               VALUES ($1, $2, $3, $4, $5, $6, NOW())""",
            [
                (str(uuid.uuid4()), octech_id,  "admin@octech.ai",       hash_password("Octech2026!"),      "Alex Octech",     "admin"),
                (str(uuid.uuid4()), hfb_id,     "cx@hfb.co.ug",          hash_password("HFB2026!"),         "Joan Nakato",     "admin"),
                (str(uuid.uuid4()), hfb_id,     "analyst@hfb.co.ug",     hash_password("HFBAnalyst2026!"),  "Brian Ssekandi",  "analyst"),
                (str(uuid.uuid4()), stanbic_id, "admin@stanbic.co.ug",   hash_password("Stanbic2026!"),     "Peter Mugisha",   "admin"),
            ]
        )

        # ----------------------------------------------------------------
        # Campaign
        # ----------------------------------------------------------------
        print("Creating campaign...")
        campaign_id = str(uuid.uuid4())
        started_at  = datetime.utcnow() - timedelta(days=21)
        completed_at = started_at + timedelta(days=3)

        await conn.execute(
            """INSERT INTO campaigns
               (id, organisation_id, name, product, description, status,
                total_contacts, started_at, completed_at, created_at)
               VALUES ($1, $2, $3, $4, $5, $6, $7, $8, $9, NOW())""",
            campaign_id, hfb_id,
            "Home Ownership Mortgage — Q1 2026 Outreach",
            "Home Ownership Mortgage",
            "Q1 2026 outreach campaign targeting potential home buyers across Uganda "
            "for HFB's Home Ownership Mortgage product.",
            "completed", 5000, started_at, completed_at
        )

        # ----------------------------------------------------------------
        # Calls — build outcome list then shuffle
        # ----------------------------------------------------------------
        print("Generating 5,000 calls...")

        outcomes = []
        for outcome, count in OUTCOME_COUNTS.items():
            outcomes.extend([outcome] * count)
        random.shuffle(outcomes)

        # Spread calls over the 3-day campaign window
        campaign_duration_seconds = int((completed_at - started_at).total_seconds())

        batch = []
        for i, outcome in enumerate(outcomes):
            name = f"{random.choice(FIRST_NAMES)} {random.choice(LAST_NAMES)}"
            phone = f"{random.choice(PHONE_PREFIXES)}{random.randint(100000, 999999)}"
            called_at = started_at + timedelta(seconds=random.randint(0, campaign_duration_seconds))
            call_time = called_at.replace(hour=random.randint(8, 17))

            duration = call_duration(outcome)
            cost = call_cost(outcome, duration)

            if outcome == "unanswered":
                status = "unanswered"
                transcript = None
                summary = None
                sentiment = None
                score = None
            else:
                status = "answered"
                sentiment = pick_sentiment()

                if outcome == "interested":
                    transcript = build_interested_transcript(name, call_time)
                    summary = random.choice(INTERESTED_SUMMARIES)
                    score = lead_score()
                elif outcome == "not_interested":
                    transcript = build_not_interested_transcript(name, call_time)
                    summary = random.choice(NOT_INTERESTED_SUMMARIES)
                    score = None
                elif outcome == "callback":
                    transcript = build_callback_transcript(name, call_time)
                    summary = random.choice(CALLBACK_SUMMARIES)
                    score = None
                elif outcome == "transferred":
                    transcript = build_transferred_transcript(name, call_time)
                    summary = random.choice(TRANSFERRED_SUMMARIES)
                    score = None
                elif outcome == "opted_out":
                    transcript = build_opted_out_transcript(name, call_time)
                    summary = random.choice(OPTED_OUT_SUMMARIES)
                    score = None

            import json
            batch.append((
                str(uuid.uuid4()),
                hfb_id,
                campaign_id,
                name,
                phone,
                status,
                outcome,
                duration,
                cost,
                json.dumps(transcript) if transcript else None,
                summary,
                sentiment,
                score,
                called_at,
            ))

            if len(batch) % 500 == 0:
                print(f"  Inserting calls {i - 498}–{i + 1}...")
                await conn.executemany(
                    """INSERT INTO calls
                       (id, organisation_id, campaign_id, contact_name, phone_number,
                        status, outcome, duration_seconds, cost_usd, transcript,
                        summary, sentiment, lead_score, called_at, created_at)
                       VALUES ($1, $2, $3, $4, $5, $6, $7, $8, $9, $10::jsonb,
                               $11, $12, $13, $14, NOW())""",
                    batch
                )
                batch = []

        # Insert any remaining
        if batch:
            print(f"  Inserting final {len(batch)} calls...")
            await conn.executemany(
                """INSERT INTO calls
                   (id, organisation_id, campaign_id, contact_name, phone_number,
                    status, outcome, duration_seconds, cost_usd, transcript,
                    summary, sentiment, lead_score, called_at, created_at)
                   VALUES ($1, $2, $3, $4, $5, $6, $7, $8, $9, $10::jsonb,
                           $11, $12, $13, $14, NOW())""",
                batch
            )

        # ----------------------------------------------------------------
        # Verification
        # ----------------------------------------------------------------
        print("\n--- Verification ---")
        total = await conn.fetchval("SELECT COUNT(*) FROM calls")
        print(f"Total calls: {total}")

        rows = await conn.fetch(
            "SELECT outcome, COUNT(*) as cnt FROM calls GROUP BY outcome ORDER BY cnt DESC"
        )
        for row in rows:
            print(f"  {row['outcome']:<20} {row['cnt']}")

        cost = await conn.fetchval("SELECT SUM(cost_usd) FROM calls")
        print(f"Total campaign cost: ${cost:.2f}")

        print("\nSeed complete. Demo credentials:")
        print("  admin@octech.ai     / Octech2026!")
        print("  cx@hfb.co.ug        / HFB2026!")
        print("  analyst@hfb.co.ug   / HFBAnalyst2026!")
        print("  admin@stanbic.co.ug / Stanbic2026!")

    finally:
        await conn.close()


if __name__ == "__main__":
    asyncio.run(seed())
