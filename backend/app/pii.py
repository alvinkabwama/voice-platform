# app/pii.py
# ─────────────────────────────────────────────────────────────────────────────
# PII (Personally Identifiable Information) redaction for call transcripts.
#
# Called in the webhook handler before any call data is written to the DB.
# Strips patterns that should never be stored: card numbers, PINs, passwords,
# OTPs, bank account numbers, and national ID numbers.
#
# Design principles:
#   - Regex-only: no ML, no external API — fast and offline
#   - Context-aware patterns: "my PIN is 1234" matches; standalone "1234" does not,
#     so we don't destroy legitimate numeric content in transcripts
#   - Replacement text is consistent ([REDACTED]) so downstream analysis that
#     reads transcripts does not crash on None values
#   - All functions are pure (no side effects) — safe to test in isolation
# ─────────────────────────────────────────────────────────────────────────────

import re
import logging

log = logging.getLogger("octech.pii")

# ── Replacement placeholder ───────────────────────────────────────────────────

REDACTED = "[REDACTED]"

# ── Patterns ──────────────────────────────────────────────────────────────────
# Each pattern is a compiled regex. Order matters for readability but not
# correctness — we apply all of them regardless.

_PATTERNS: list[tuple[str, re.Pattern]] = [

    # Card numbers — 13–19 digits, optionally separated by spaces or hyphens.
    # Luhn validation is intentionally skipped: a false negative (letting a real
    # card number through) is worse than a false positive (redacting a long number).
    # Anchored to non-digit boundaries so "account 12345678" is not matched.
    (
        "card_number",
        re.compile(r"\b(?:\d[ -]?){13,19}\b"),
    ),

    # CVV/CVC — 3-4 digits near security code keywords.
    (
        "cvv",
        re.compile(
            r"\b(?:cvv|cvc|cvv2|cvc2|security\s+code)\b[\s:is]*\b\d{3,4}\b",
            re.IGNORECASE,
        ),
    ),

    # PIN — 4-8 digits following a PIN/passcode keyword.
    (
        "pin",
        re.compile(
            r"\b(?:pin|p\.i\.n|passcode|pass\s+code)\b[\s:is]*\b\d{4,8}\b",
            re.IGNORECASE,
        ),
    ),

    # Password spoken aloud — "my password is abc123" / "password: secret".
    # Captures the keyword + everything up to end of word / sentence boundary.
    (
        "password",
        re.compile(
            r"\b(?:password|passphrase|secret)\b[\s:is]+\S+",
            re.IGNORECASE,
        ),
    ),

    # OTP / verification code — 4-8 digit code following OTP keywords.
    (
        "otp",
        re.compile(
            r"\b(?:otp|one[\s-]time[\s-](?:password|code|pin)|verification\s+code|auth(?:entication)?\s+code)\b[\s:is]*\b\d{4,8}\b",
            re.IGNORECASE,
        ),
    ),

    # Bank account numbers — 10-16 consecutive digits following account keywords.
    # Shorter sequences (e.g. "loan 1234") are not matched to avoid false positives.
    (
        "account_number",
        re.compile(
            r"\b(?:account\s*(?:number|no\.?|#)?|acc\.?\s*(?:number|no\.?|#)?)\s*[:is]*\s*\b\d{10,16}\b",
            re.IGNORECASE,
        ),
    ),

    # Uganda National ID — format: CM followed by 14 digits (e.g. CM90100012345678)
    # or the spoken variant "national ID number is 12345678901234"
    (
        "national_id",
        re.compile(
            r"\b(?:CM\d{14}|(?:national\s+id|NIN)\b[\s:is]*\b\d{10,16})\b",
            re.IGNORECASE,
        ),
    ),
]


def redact_text(text: str) -> str:
    """
    Applies all PII patterns to a single string and returns the sanitised version.
    Each match is replaced with REDACTED. Logs a warning for every hit so the
    team can track how often PII appears in calls.
    """
    if not text:
        return text

    result = text
    for label, pattern in _PATTERNS:
        redacted, count = pattern.subn(REDACTED, result)
        if count:
            log.warning("PII redaction: removed %d %s instance(s) from text", count, label)
        result = redacted

    return result


def redact_transcript(transcript: list[dict] | None) -> list[dict] | None:
    """
    Redacts PII from every turn in a Vapi-style transcript.

    Each turn looks like:
        {"speaker": "Agent", "text": "...", "timestamp": "00:01:23"}

    Returns the same list structure with the "text" field sanitised.
    Returns None unchanged so the caller does not need to guard.
    """
    if not transcript:
        return transcript

    return [
        {**turn, "text": redact_text(turn.get("text", ""))}
        for turn in transcript
    ]


def redact_call_data(
    transcript: list[dict] | None,
    summary: str | None,
) -> tuple[list[dict] | None, str | None]:
    """
    Convenience wrapper that redacts both the transcript and the AI summary
    in a single call. Returns (redacted_transcript, redacted_summary).

    Used in the webhook handler immediately before writing a Call record:

        transcript, summary = redact_call_data(transcript, summary)
        new_call = Call(transcript=transcript, summary=summary, ...)
    """
    return redact_transcript(transcript), redact_text(summary) if summary else summary
