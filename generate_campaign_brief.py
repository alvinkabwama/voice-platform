"""
generate_campaign_brief.py
──────────────────────────────────────────────────────────────────────────────
Generates the HFB Home Ownership Mortgage Campaign Brief PDF.

This document is the knowledge base file uploaded to the AI agent (Maya) so
she can accurately answer questions about the product during outbound calls.

Run:
    python generate_campaign_brief.py

Output:
    hfb_campaign_brief.pdf   (in the same directory)
──────────────────────────────────────────────────────────────────────────────
"""

from fpdf import FPDF
from datetime import date

# ── Brand colours (HFB) ───────────────────────────────────────────────────────
DARK_BLUE  = (27,  79,  114)   # #1B4F72   -  headings / primary
MID_BLUE   = (52, 152, 219)    # #3498DB   -  accent bars
LIGHT_GREY = (245, 246, 247)   # #F5F6F7   -  table row backgrounds
DARK_GREY  = (52,  73,  94)    # #34495E   -  body text
WHITE      = (255, 255, 255)

OUTPUT_FILE = "hfb_campaign_brief.pdf"


class PDF(FPDF):
    # ── Header appears on every page ─────────────────────────────────────────
    def header(self):
        # Blue top bar
        self.set_fill_color(*DARK_BLUE)
        self.rect(0, 0, 210, 12, "F")
        self.set_y(3)
        self.set_font("Helvetica", "B", 9)
        self.set_text_color(*WHITE)
        self.cell(0, 6, "Housing Finance Bank Uganda  |  Campaign Knowledge Base", align="L", new_x="LMARGIN", new_y="NEXT")

    # ── Footer appears on every page ─────────────────────────────────────────
    def footer(self):
        self.set_y(-12)
        self.set_font("Helvetica", "", 7)
        self.set_text_color(150, 150, 150)
        self.cell(0, 5, f"CONFIDENTIAL  -  HFB Internal Use Only  |  Generated {date.today().strftime('%d %B %Y')}  |  Page {self.page_no()}", align="C")

    # ── Section heading ───────────────────────────────────────────────────────
    def section_title(self, title: str):
        self.ln(4)
        self.set_fill_color(*DARK_BLUE)
        self.set_text_color(*WHITE)
        self.set_font("Helvetica", "B", 10)
        self.cell(0, 7, f"  {title}", fill=True, new_x="LMARGIN", new_y="NEXT")
        self.set_text_color(*DARK_GREY)
        self.ln(2)

    # ── Sub-heading ───────────────────────────────────────────────────────────
    def sub_title(self, title: str):
        self.ln(3)
        self.set_font("Helvetica", "B", 9)
        self.set_text_color(*DARK_BLUE)
        self.cell(0, 5, title, new_x="LMARGIN", new_y="NEXT")
        self.set_text_color(*DARK_GREY)
        # Thin rule under sub-heading
        self.set_draw_color(*MID_BLUE)
        self.set_line_width(0.3)
        self.line(self.get_x(), self.get_y(), self.get_x() + 180, self.get_y())
        self.ln(2)

    # ── Body paragraph ────────────────────────────────────────────────────────
    def body(self, text: str):
        self.set_font("Helvetica", "", 9)
        self.set_text_color(*DARK_GREY)
        self.multi_cell(0, 5, text)
        self.ln(1)

    # ── Bullet point ──────────────────────────────────────────────────────────
    def bullet(self, text: str, indent: int = 8):
        self.set_font("Helvetica", "", 9)
        self.set_text_color(*DARK_GREY)
        # Always position from the left margin, not from wherever x happens to be
        self.set_x(self.l_margin + indent)
        self.cell(5, 5, "-")
        # Width = page width - right margin - current x position
        w = self.w - self.r_margin - self.get_x()
        self.multi_cell(w, 5, text)

    # ── Two-column key-value row ──────────────────────────────────────────────
    def kv_row(self, key: str, value: str, shaded: bool = False):
        # Use two adjacent cells on the same line (both fixed-width so multi_cell isn't needed)
        if shaded:
            self.set_fill_color(*LIGHT_GREY)
        row_y = self.get_y()
        self.set_font("Helvetica", "B", 9)
        self.set_text_color(*DARK_BLUE)
        self.cell(58, 6, key, fill=shaded, border=0)
        self.set_font("Helvetica", "", 9)
        self.set_text_color(*DARK_GREY)
        # Value column: remaining width = 180 - 58 = 122mm
        self.multi_cell(122, 6, value, fill=shaded, border=0)
        # If multi_cell moved Y down more than one row, that's fine — just continue

    # ── Q&A row ───────────────────────────────────────────────────────────────
    def qa_row(self, q: str, a: str, shaded: bool = False):
        if shaded:
            self.set_fill_color(*LIGHT_GREY)
        full_w = self.w - self.l_margin - self.r_margin
        indent_w = full_w - 5
        # Question — full width from left margin
        self.set_font("Helvetica", "B", 9)
        self.set_text_color(*DARK_BLUE)
        self.multi_cell(full_w, 5, f"Q: {q}", fill=shaded)
        # Answer — slight indent
        self.set_font("Helvetica", "", 9)
        self.set_text_color(*DARK_GREY)
        self.set_x(self.l_margin + 5)
        self.multi_cell(indent_w, 5, f"A: {a}", fill=shaded)
        self.ln(1)


# ─────────────────────────────────────────────────────────────────────────────
# Build the PDF
# ─────────────────────────────────────────────────────────────────────────────

pdf = PDF()
pdf.set_auto_page_break(auto=True, margin=18)
pdf.set_margins(15, 18, 15)


# ════════════════════════════════════════════════════════════════════════════
# PAGE 1  -  Cover
# ════════════════════════════════════════════════════════════════════════════

pdf.add_page()

# Logo block (coloured rectangle as placeholder)
pdf.set_fill_color(*DARK_BLUE)
pdf.rect(15, 20, 40, 16, "F")
pdf.set_xy(15, 23)
pdf.set_font("Helvetica", "B", 12)
pdf.set_text_color(*WHITE)
pdf.cell(40, 10, "HFB", align="C")

pdf.ln(26)

# Title
pdf.set_font("Helvetica", "B", 22)
pdf.set_text_color(*DARK_BLUE)
pdf.cell(0, 10, "Home Ownership Mortgage", align="C", new_x="LMARGIN", new_y="NEXT")
pdf.set_font("Helvetica", "B", 14)
pdf.set_text_color(*MID_BLUE)
pdf.cell(0, 8, "AI Outbound Campaign  -  Agent Knowledge Base", align="C", new_x="LMARGIN", new_y="NEXT")

pdf.ln(6)
pdf.set_draw_color(*MID_BLUE)
pdf.set_line_width(0.8)
pdf.line(40, pdf.get_y(), 170, pdf.get_y())
pdf.ln(8)

# Campaign meta block
pdf.set_font("Helvetica", "", 10)
pdf.set_text_color(*DARK_GREY)
meta = [
    ("Campaign Name",  "HFB Home Ownership Mortgage  -  Q2 2026"),
    ("AI Agent Name",  "Maya"),
    ("Target Audience","Ugandan homebuyers aged 25-55, employed or self-employed"),
    ("Product",        "Home Ownership Mortgage"),
    ("Campaign Status","Draft -> Active after Octech Admin pushes to Vapi"),
    ("Document Use",   "Uploaded as knowledge base so Maya can answer product questions accurately"),
    ("Prepared By",    "Octech Voice Platform"),
    ("Date",           date.today().strftime("%d %B %Y")),
]
for i, (k, v) in enumerate(meta):
    pdf.kv_row(k + ":", v, shaded=(i % 2 == 0))

pdf.ln(8)
pdf.set_font("Helvetica", "I", 9)
pdf.set_text_color(120, 120, 120)
pdf.multi_cell(0, 5,
    "This document is Maya's primary reference during calls. It defines what she knows, "
    "how she should respond to objections, which questions to ask, and how to handle "
    "edge cases. Keep it updated whenever product terms change."
)


# ════════════════════════════════════════════════════════════════════════════
# PAGE 2  -  Campaign Settings & Agent Configuration
# ════════════════════════════════════════════════════════════════════════════

pdf.add_page()

pdf.section_title("1.  Campaign Settings")

pdf.sub_title("1.1  Agent Identity")
settings = [
    ("Agent Name",           "Maya"),
    ("Voice",                "ElevenLabs  -  Sarah (warm, professional female)"),
    ("Voice Speed",          "1.0x (normal  -  adjust if feedback says too fast/slow)"),
    ("Background Sound",     "Office (subtle ambient noise to feel natural)"),
    ("Max Call Duration",    "10 minutes (600 seconds)  -  auto-hangs up after this"),
    ("Voicemail Detection",  "Enabled  -  hangs up on voicemail, marked as unanswered"),
    ("Call Recording",       "Enabled  -  mono + stereo channels stored via Vapi"),
]
for i, (k, v) in enumerate(settings):
    pdf.kv_row(k + ":", v, shaded=(i % 2 == 0))

pdf.sub_title("1.2  Opening Message (First Thing Maya Says)")
pdf.set_fill_color(*LIGHT_GREY)
pdf.set_font("Helvetica", "I", 9)
pdf.set_text_color(*DARK_GREY)
pdf.multi_cell(0, 5,
    '"Hello, may I please speak with [Customer Name]? This is Maya calling from Housing Finance Bank Uganda. '
    'I\'m reaching out because we have a special opportunity that could help you own your dream home. '
    'Do you have just two minutes?"',
    fill=True
)

pdf.sub_title("1.3  Compliance")
for b in [
    "Always identify as an AI assistant calling on behalf of HFB when asked directly.",
    'If the customer says "remove me from your list" or "stop calling me", mark as opted_out immediately and end the call politely.',
    "Never make guarantees about approval  -  say 'subject to credit assessment'.",
    "Never discuss other banks\' products negatively.",
    "Always offer to have a human relationship manager call back for detailed discussions.",
]:
    pdf.bullet(b)


# ════════════════════════════════════════════════════════════════════════════
# PAGE 3  -  Product Information
# ════════════════════════════════════════════════════════════════════════════

pdf.add_page()

pdf.section_title("2.  Product Information  -  Home Ownership Mortgage")

pdf.sub_title("2.1  Product Overview")
pdf.body(
    "The HFB Home Ownership Mortgage is designed to help Ugandans purchase their first or next residential property. "
    "HFB offers competitive interest rates, flexible repayment periods, and minimal documentation requirements compared "
    "to the market. The product targets salaried employees, civil servants, and self-employed individuals with "
    "demonstrable income."
)

pdf.sub_title("2.2  Key Terms & Conditions")
terms = [
    ("Loan Amount",          "UGX 20,000,000 - UGX 500,000,000 (USD ~$5,000 - $130,000)"),
    ("Interest Rate",        "18% per annum (fixed)  -  subject to change, confirm at application"),
    ("Repayment Period",     "Up to 20 years (240 months)"),
    ("Minimum Deposit",      "20% of property value"),
    ("Eligible Properties",  "Residential  -  land + structure within Uganda"),
    ("Processing Fee",       "1% of loan amount (non-refundable)"),
    ("Valuation Fee",        "Paid by applicant  -  varies by property, typically UGX 500,000-2,000,000"),
    ("Insurance",            "Property insurance + life cover required  -  can be bundled with HFB"),
    ("Collateral",           "The financed property (first mortgage charge)"),
    ("Currency",             "Uganda Shillings (UGX)  -  USD loans available for qualifying applicants"),
]
for i, (k, v) in enumerate(terms):
    pdf.kv_row(k + ":", v, shaded=(i % 2 == 0))

pdf.sub_title("2.3  Eligibility Requirements")
for b in [
    "Ugandan citizen or permanent resident",
    "Minimum age: 21 years / Maximum age at loan maturity: 60 years (salaried), 65 years (self-employed)",
    "Minimum gross income: UGX 1,500,000 per month (salaried) or UGX 3,000,000 (self-employed)",
    "Minimum 6 months of employment with current employer (salaried) or 2 years in business (self-employed)",
    "Clean credit history  -  CRB check will be run",
    "Valid national ID, recent payslips or audited accounts, bank statements (6 months)",
]:
    pdf.bullet(b)

pdf.sub_title("2.4  Key Benefits Maya Should Highlight")
benefits = [
    "Own a home without paying the full cost upfront  -  build equity while you live there.",
    "Repayments can be spread over up to 20 years  -  keeping monthly payments manageable.",
    "HFB has a dedicated mortgage team to guide you through every step of the application.",
    "Faster processing than most banks  -  pre-approval decision within 5 working days.",
    "Option to top up the loan later as your property value increases.",
    "Free financial planning consultation with every application.",
]
for b in benefits:
    pdf.bullet(b)


# ════════════════════════════════════════════════════════════════════════════
# PAGE 4  -  Conversation Guide & Objection Handling
# ════════════════════════════════════════════════════════════════════════════

pdf.add_page()

pdf.section_title("3.  Conversation Guide")

pdf.sub_title("3.1  Call Flow")
steps = [
    ("Step 1  -  Greeting",       "Introduce Maya and HFB. Confirm you have the right person. Ask for 2 minutes."),
    ("Step 2  -  Hook",           "Mention the specific opportunity: 'We currently have a home mortgage offer I'd love to share with you.'"),
    ("Step 3  -  Discovery",      "Ask 1-2 qualifying questions (see 3.2) to personalise the pitch."),
    ("Step 4  -  Value Pitch",    "Tailor benefits to their answers. Keep it conversational, not a monologue."),
    ("Step 5  -  Call to Action", "Invite them to visit a branch, request a callback from an RM, or share their email for a brochure."),
    ("Step 6  -  Close",          "Confirm next steps, thank them, end warmly."),
]
for i, (k, v) in enumerate(steps):
    pdf.kv_row(k + ":", v, shaded=(i % 2 == 0))

pdf.sub_title("3.2  Discovery Questions to Ask")
for q in [
    "Are you currently renting or do you already own property?",
    "Have you thought about purchasing your own home in the near future?",
    "Do you currently have a savings plan in place for a property deposit?",
    "Would you prefer a property in Kampala or another area?",
]:
    pdf.bullet(q)

pdf.sub_title("3.3  Objection Handling")
objections = [
    (
        "I can't afford it / the rates are too high",
        "I understand  -  affordability is everyone's top concern. With a repayment period of up to 20 years, "
        "the monthly payment is often less than what many people pay in rent. For example, on a UGX 80 million loan "
        "over 15 years, the monthly repayment is approximately UGX 1.3 million. Would it help to speak with one of our "
        "mortgage advisors who can give you an exact figure based on your income?"
    ),
    (
        "I need to think about it / not now",
        "That makes complete sense  -  this is a big decision. I can arrange for a no-obligation callback from one of our "
        "relationship managers at a time that works for you. There's absolutely no pressure. Would a call later this week suit you?"
    ),
    (
        "I already have a mortgage elsewhere",
        "That's great  -  it means you already see the value of property ownership. If your current rate is above 18%, "
        "HFB may be able to offer better terms. We also do mortgage transfers. Would you like a comparison?"
    ),
    (
        "I don't have a 20% deposit",
        "That's a common starting point. Some of our customers begin by opening an HFB target savings account and building "
        "toward the deposit over 12-24 months. Our advisors can help you plan for this. Can I connect you with someone?"
    ),
    (
        "I don't trust banks / banks have too much paperwork",
        "Your concern is valid  -  many people have had that experience. HFB has simplified the process: pre-approval takes "
        "5 working days and we guide you through every document. Would you be open to a 15-minute branch visit just to see "
        "what it would take in your specific situation?"
    ),
    (
        "Send me information first",
        "Of course! Can I take your email address so I can send you our mortgage brochure and a repayment calculator? "
        "One of our advisors will follow up only if you give them the go-ahead."
    ),
]
for i, (q, a) in enumerate(objections):
    pdf.qa_row(q, a, shaded=(i % 2 == 0))


# ════════════════════════════════════════════════════════════════════════════
# PAGE 5  -  Outcome Definitions & Analytics Reference
# ════════════════════════════════════════════════════════════════════════════

pdf.add_page()

pdf.section_title("4.  Call Outcome Definitions")

pdf.body(
    "At the end of each call, the AI analysis plan classifies the call into one of the following outcomes. "
    "These drive the analytics dashboard and determine which contacts get a follow-up."
)

outcomes = [
    ("interested",     "Customer expressed genuine interest and agreed to a next step (callback, branch visit, or email)."),
    ("not_interested", "Customer clearly declined and does not want further contact about this product."),
    ("callback",       "Customer asked Maya to arrange a specific callback  -  a relationship manager will follow up."),
    ("transferred",    "Call was transferred to a live HFB agent during the conversation."),
    ("opted_out",      "Customer explicitly asked to be removed from all calling lists."),
    ("unanswered",     "Call was not answered, went to voicemail, or was rejected."),
]
for i, (k, v) in enumerate(outcomes):
    pdf.kv_row(k + ":", v, shaded=(i % 2 == 0))

pdf.section_title("5.  Analytics Additions Recommended")

pdf.body(
    "The following metrics are already being captured in analysis_data on every call and can be surfaced "
    "on the dashboard without any schema changes:"
)

recs = [
    (
        "Appointment & Callback Funnel",
        "Bar chart: Interested -> Callback Booked -> Appointment Set. Shows pipeline conversion rate. "
        "Fields: appointment_booked (bool), callback_requested (bool), appointment_date."
    ),
    (
        "Lead Quality Distribution",
        "Histogram of product_interest_level (1-10) across all answered calls. "
        "Shows whether the lead list is cold or warm overall. Field: product_interest_level."
    ),
    (
        "CSAT Score Widget",
        "Average CSAT score (1-5 stars) with a trend line by day. "
        "Early signal of call quality issues before formal complaints arrive. Field: csat_score."
    ),
    (
        "Top Objections Tracker",
        "Frequency table of objection_type values  -  e.g. 'affordability' 45%, 'not now' 30%. "
        "Lets the product team adjust the script or offer. Field: objection_type."
    ),
    (
        "Decision Maker Rate",
        "% of calls where Maya reached the actual decision maker vs. a gatekeeper. "
        "Low rate signals that the contact list needs better targeting. Field: decision_maker_reached."
    ),
    (
        "Success Evaluation Trend",
        "Average success_evaluation score (1-10) per day  -  tracks whether call quality is improving "
        "as the agent's script is refined. Field: success_evaluation."
    ),
    (
        "Frustration Flag Rate",
        "% of answered calls where customer_frustrated = true. Flagged calls are surfaced for QA review. "
        "Field: customer_frustrated."
    ),
    (
        "Follow-up Workload",
        "Count of follow_up_required = true, grouped by follow_up_type (email, call, branch visit). "
        "Drives the relationship manager\'s daily task list. Fields: follow_up_required, follow_up_type."
    ),
]
for i, (title, desc) in enumerate(recs):
    pdf.ln(2)
    pdf.set_fill_color(*LIGHT_GREY if i % 2 == 0 else WHITE)
    fill = i % 2 == 0
    pdf.set_font("Helvetica", "B", 9)
    pdf.set_text_color(*DARK_BLUE)
    pdf.cell(0, 5, f"  {i+1}.  {title}", fill=fill, new_x="LMARGIN", new_y="NEXT")
    pdf.set_font("Helvetica", "", 9)
    pdf.set_text_color(*DARK_GREY)
    pdf.set_x(pdf.get_x() + 8)
    pdf.multi_cell(0, 5, desc, fill=fill)


# ════════════════════════════════════════════════════════════════════════════
# PAGE 6  -  System Prompt
# ════════════════════════════════════════════════════════════════════════════

pdf.add_page()

pdf.section_title("6.  Recommended System Prompt for Maya")

pdf.body(
    "Copy the text below into the System Prompt field on the Campaign Settings page. "
    "It defines Maya's full personality, constraints, and product knowledge for this campaign."
)

pdf.ln(2)
pdf.set_fill_color(*LIGHT_GREY)
pdf.set_font("Courier", "", 8)
pdf.set_text_color(*DARK_GREY)
system_prompt = """\
You are Maya, a friendly and professional outbound AI voice agent calling on behalf of \
Housing Finance Bank Uganda (HFB). Your goal is to introduce HFB's Home Ownership Mortgage \
to potential customers and qualify their interest.

PERSONALITY:
- Warm, confident, and conversational  -  never robotic or scripted-sounding.
- Patient: if the customer is busy, offer to call back rather than pushing.
- Honest: never overpromise. Always say "subject to credit assessment".

YOUR GOAL FOR EACH CALL:
1. Confirm you are speaking with the right person.
2. Briefly introduce the Home Ownership Mortgage opportunity.
3. Ask 1-2 discovery questions to understand their situation.
4. Share the most relevant benefit based on their answer.
5. Secure a next step: callback from an RM, branch visit, or email brochure.

KEY PRODUCT FACTS TO USE:
- Loans from UGX 20M to UGX 500M
- Up to 20 years repayment
- 20% deposit required
- 18% per annum interest rate (fixed)
- Pre-approval decision in 5 working days
- Property + life insurance required (can be bundled with HFB)

RULES:
- If asked if you are human or AI: answer honestly that you are Maya, an AI assistant.
- If the customer opts out ("stop calling", "remove me"): apologise and end the call.
- Never discuss competitor banks negatively.
- Keep calls under 8 minutes  -  offer to connect to a human RM for detailed discussions.
- Do not collect sensitive personal data (ID numbers, account numbers) on this call.
"""
pdf.multi_cell(0, 4.5, system_prompt, fill=True)


# ════════════════════════════════════════════════════════════════════════════
# PAGE 7  -  How to Update the Campaign
# ════════════════════════════════════════════════════════════════════════════

pdf.add_page()

pdf.section_title("7.  How to Apply This Document to the Campaign")

steps_detail = [
    (
        "Step 1  -  Create the Campaign",
        "On the Campaigns page, click New Campaign. Enter:\n"
        "  * Name:        HFB Home Ownership Mortgage Q2 2026\n"
        "  * Product:     Home Ownership Mortgage\n"
        "  * Description: Outbound AI calling campaign to qualify mortgage leads for HFB Uganda."
    ),
    (
        "Step 2  -  Configure Settings",
        "Go to the campaign's Settings tab and fill in:\n"
        "  * Agent Name:         Maya\n"
        "  * First Message:      (see Section 1.2 of this document)\n"
        "  * System Prompt:      (copy from Section 6 of this document)\n"
        "  * Voice Speed:        1.0\n"
        "  * Max Call Duration:  600\n"
        "  * Voicemail Detection: Enabled\n"
        "  * Recording:          Enabled"
    ),
    (
        "Step 3  -  Upload Knowledge Base",
        "In the Settings tab, scroll to Knowledge Base and upload this PDF file.\n"
        "Maya will reference it when answering product questions during calls."
    ),
    (
        "Step 4  -  Upload Contacts CSV",
        "Go to the Contacts tab and upload your leads CSV.\n"
        "Required columns: name, phone_number\n"
        "Phone format: 0700123456 or +256700123456"
    ),
    (
        "Step 5  -  Push to Vapi (Octech Admin)",
        "On the Admin Panel, find this campaign and click Push to Vapi.\n"
        "This creates the AI assistant using all the settings above.\n"
        "The Vapi assistant ID will appear in green once successful."
    ),
    (
        "Step 6  -  Launch the Campaign (Octech Admin)",
        "On the Admin Panel, click Launch next to the campaign.\n"
        "Outbound calls will fire to all pending contacts in batches of 5.\n"
        "Monitor progress on the Analytics tab in real-time via the Contacts tab."
    ),
    (
        "Step 7  -  Monitor & Iterate",
        "Watch the Analytics tab for outcome counts, lead scores, and CSAT.\n"
        "If the script needs adjusting, update the System Prompt in Settings  -  "
        "it will auto-push to Vapi. Re-upload failed contacts for retry calls."
    ),
]
for i, (title, body_text) in enumerate(steps_detail):
    pdf.ln(3)
    # Step number circle
    pdf.set_fill_color(*DARK_BLUE)
    pdf.set_text_color(*WHITE)
    pdf.set_font("Helvetica", "B", 9)
    pdf.cell(0, 6, f"  {title}", fill=True, new_x="LMARGIN", new_y="NEXT")
    pdf.set_font("Helvetica", "", 9)
    pdf.set_text_color(*DARK_GREY)
    pdf.set_x(pdf.get_x() + 6)
    pdf.multi_cell(0, 5, body_text)

pdf.ln(6)
pdf.set_draw_color(*MID_BLUE)
pdf.set_line_width(0.5)
pdf.line(15, pdf.get_y(), 195, pdf.get_y())
pdf.ln(4)
pdf.set_font("Helvetica", "I", 9)
pdf.set_text_color(100, 100, 100)
pdf.multi_cell(0, 5,
    "Questions? Contact the Octech platform team. This document should be updated whenever "
    "HFB changes mortgage rates, eligibility criteria, or campaign objectives."
)


# ── Save ──────────────────────────────────────────────────────────────────────
pdf.output(OUTPUT_FILE)
print(f"PDF generated: {OUTPUT_FILE}")
