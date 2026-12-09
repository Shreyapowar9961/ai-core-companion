import re
from typing import Optional, Tuple


E164_STRICT_RE = re.compile(r"^\+[1-9]\d{7,14}$")


def normalize_strip_phone(raw_number: Optional[str]) -> str:
    """Removes whitespace, dashes, and parentheses while preserving leading + if present."""
    if not raw_number:
        return ""
    return re.sub(r"[\s\-\(\)\.]+", "", str(raw_number).strip())


def validate_international_whatsapp_number(
    whatsapp_number: Optional[str],
    primary_phone: Optional[str] = None,
    subject_label: str = "Patient"
) -> Tuple[bool, Optional[str], Optional[str]]:
    """
    Validates a recipient's own WhatsApp/phone number in strict international E.164 format.
    Never guesses a missing country code and never falls back across patient/caregiver contacts.

    Returns:
        (is_valid, digits_only_for_whatsapp, error_reason)
    """
    raw = (whatsapp_number or "").strip() or (primary_phone or "").strip()
    source_label = "WhatsApp number" if (whatsapp_number or "").strip() else "phone number"

    if not raw:
        return (
            False,
            None,
            f"{subject_label} phone / WhatsApp number is missing. Add an international number with country code (e.g. +9198XXXXXXXX) before sharing."
        )

    cleaned = normalize_strip_phone(raw)

    if not cleaned.startswith("+"):
        return (
            False,
            None,
            f"{subject_label} {source_label} ('{raw}') is missing an international '+' country code (e.g. +91). Update the number in international format — country codes are never guessed."
        )

    if not E164_STRICT_RE.match(cleaned):
        return (
            False,
            None,
            f"{subject_label} {source_label} ('{raw}') is invalid. Use full international format starting with + and 8–15 digits (e.g. +9198XXXXXXXX)."
        )

    digits_only = cleaned.lstrip("+")
    return True, digits_only, None


def mask_phone_number(raw_number: Optional[str]) -> Optional[str]:
    """
    Produces a privacy-preserving masked representation for doctor recipient confirmation,
    e.g. '+919800000012' -> '+91••••••0012'.
    """
    if not raw_number or not raw_number.strip():
        return None
    cleaned = normalize_strip_phone(raw_number)
    if len(cleaned) <= 6:
        return "•" * max(0, len(cleaned) - 2) + cleaned[-2:]
    prefix_len = 3 if cleaned.startswith("+") else 2
    masked_count = max(4, len(cleaned) - prefix_len - 4)
    return f"{cleaned[:prefix_len]}{'•' * masked_count}{cleaned[-4:]}"
