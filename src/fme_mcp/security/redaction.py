"""Redaction engine: Prevents sensitive secrets and PII from leaking to AI models."""

from __future__ import annotations

import re
from typing import Any


def _luhn_valid(digits: str) -> bool:
    """Validate a payment card number using ISO 7812 MII prefix and Luhn checksum."""
    if not (13 <= len(digits) <= 19) or not digits.isdigit():
        return False
    if digits[0] not in {"3", "4", "5", "6"}:
        return False
    total = 0
    reverse_digits = digits[::-1]
    for idx, ch in enumerate(reverse_digits):
        n = int(ch)
        if idx % 2 == 1:
            n *= 2
            if n > 9:
                n -= 9
        total += n
    return total % 10 == 0


def _redact_card_match(match: re.Match[str]) -> str:
    """Redact matched digit sequence only when it passes Luhn validation."""
    raw = match.group(0)
    digits = re.sub(r"\D", "", raw)
    if _luhn_valid(digits):
        return "[REDACTED_CARD]"
    return raw


def _redact_iban_match(match: re.Match[str]) -> str:
    """Redact matched IBAN-like token when length and BBAN digits match ISO 13616."""
    raw = match.group(0)
    compact = re.sub(r"\s+", "", raw)
    if 15 <= len(compact) <= 34 and any(c.isdigit() for c in compact[4:]):
        return "[REDACTED_IBAN]"
    return raw


def _redact_intl_phone_match(match: re.Match[str]) -> str:
    """Redact matched international E.164/spaced phone number if digit count is 8..15."""
    raw = match.group(0)
    digits = re.sub(r"\D", "", raw)
    if 8 <= len(digits) <= 15:
        return "[REDACTED_PHONE]"
    return raw


_SECRET_KEYS_GROUP = (
    r"api[_-]?key|client[_-]?secret|auth[_-]?token|access[_-]?token|refresh[_-]?token|"
    r"fme[_-]?flow[_-]?token|encryption[_-]?key|private[_-]?key|connection[_-]?string|"
    r"password|passwd|pwd|secret|token|dsn"
)


class RedactionEngine:
    """Detects and masks sensitive credentials and personal data."""

    MAX_DEPTH = 32

    SENSITIVE_KEY_NAMES: frozenset[str] = frozenset(
        {
            "password",
            "passwd",
            "pwd",
            "secret",
            "api_key",
            "apikey",
            "token",
            "auth_token",
            "access_token",
            "refresh_token",
            "fme_flow_token",
            "encryption_key",
            "private_key",
            "client_secret",
            "dsn",
            "connection_string",
            "email",
            "mail",
            "phone",
            "tel",
            "mobile",
            "iban",
            "ssn",
            "nir",
            "national_id",
            "dob",
            "birth_date",
            "first_name",
            "last_name",
            "full_name",
        }
    )

    PATTERNS: list[tuple[re.Pattern[str], Any]] = [
        # PEM private key blocks
        (
            re.compile(
                r"-----BEGIN [A-Z0-9 ]*PRIVATE KEY-----[\s\S]*?-----END [A-Z0-9 ]*PRIVATE KEY-----",
                re.MULTILINE,
            ),
            "[REDACTED_PRIVATE_KEY]",
        ),
        # Credentialed URLs (://user:pass@host) before email regex
        (
            re.compile(
                r"(https?|ftp|postgres(?:ql)?|mysql|redis|amqp|mssql)://[^\s/:@]+:[^\s/@]+@",
                re.IGNORECASE,
            ),
            r"\1://[REDACTED_SECRET]@",
        ),
        # FME Flow tokens (fmetoken token=...)
        (
            re.compile(
                r"\bfmetoken\s+token\s*=\s*['\"]?[A-Za-z0-9_\-\.+/=]{6,}['\"]?",
                re.IGNORECASE,
            ),
            "fmetoken token=[REDACTED_SECRET]",
        ),
        # Bearer tokens (including base64 +/=/.- and JWTs >= 8 chars)
        (
            re.compile(r"\bBearer\s+[A-Za-z0-9_\-\.+/=]{8,}", re.IGNORECASE),
            "Bearer [REDACTED_TOKEN]",
        ),
        # Standalone JWTs (eyJ...)
        (
            re.compile(r"\beyJ[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,}\b"),
            "[REDACTED_TOKEN]",
        ),
        # Key-value / JSON secret pairs with quoted values (supports spaces & FME DSNs)
        (
            re.compile(
                rf"([\"']?\b(?:{_SECRET_KEYS_GROUP})\b[\"']?\s*[:=]\s*)(?:\"[^\"]+\"|'[^']+')",
                re.IGNORECASE,
            ),
            r"\1[REDACTED]",
        ),
        # Key-value secret pairs with unquoted values
        (
            re.compile(
                rf"([\"']?\b(?:{_SECRET_KEYS_GROUP})\b[\"']?\s*[:=]\s*)(?!\[REDACTED)([^\s,;'\"]+)",
                re.IGNORECASE,
            ),
            r"\1[REDACTED]",
        ),
        # Email addresses
        (
            re.compile(r"\b[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,24}\b"),
            "[REDACTED_EMAIL]",
        ),
        # EU/International IBANs (compact or space-grouped)
        (
            re.compile(r"\b[A-Z]{2}\d{2}(?:\s?[A-Z0-9]){11,30}\b"),
            _redact_iban_match,
        ),
        # French NIR (INSEE 13-15 chars) and hyphenated SSN-like national IDs
        (
            re.compile(
                r"\b[12][\s.-]?\d{2}[\s.-]?(?:0[1-9]|1[0-2]|20|62|63)[\s.-]?(?:\d{2}|2[ABab])[\s.-]?\d{3}[\s.-]?\d{3}(?:[\s.-]?\d{2})?\b"
            ),
            "[REDACTED_NATIONAL_ID]",
        ),
        (
            re.compile(r"\b(?!000|666|9\d\d)\d{3}-(?!00)\d{2}-(?!0000)\d{4}\b"),
            "[REDACTED_NATIONAL_ID]",
        ),
        # Payment card numbers (13-19 digits with optional space/hyphen separators, Luhn-checked)
        (
            re.compile(r"(?<!\d)(?:\d[ -]?){12,18}\d(?!\d)"),
            _redact_card_match,
        ),
        # International E.164 / EU phone numbers (avoids coordinates and dates)
        (
            re.compile(r"(?<![\w+])\+[1-9]\d{0,2}(?:[\s.-]?\(?\d{1,4}\)?){2,6}(?!\w)"),
            _redact_intl_phone_match,
        ),
        (
            re.compile(r"\b0[1-9](?:[\s.-]\d{2}){4}\b|\b0[1-9]\d{8}\b"),
            "[REDACTED_PHONE]",
        ),
    ]

    @classmethod
    def _is_sensitive_key(cls, key: str) -> bool:
        """Check whether a dictionary key name denotes sensitive credentials or PII."""
        normalized = key.strip().lower().replace("-", "_")
        if normalized in cls.SENSITIVE_KEY_NAMES:
            return True
        return normalized.endswith(
            ("_password", "_passwd", "_secret", "_token", "_api_key", "_private_key")
        )

    @classmethod
    def redact_text(cls, text: str) -> str:
        """Mask secrets and PII inside a string."""
        if not text:
            return text
        redacted = text
        for pattern, replacement in cls.PATTERNS:
            redacted = pattern.sub(replacement, redacted)
        return redacted

    @classmethod
    def redact_data(cls, data: Any, _depth: int = 0) -> Any:
        """Recursively redact strings and sensitive keys within nested structures."""
        if _depth > cls.MAX_DEPTH:
            return data
        if isinstance(data, str):
            return cls.redact_text(data)
        if isinstance(data, dict):
            redacted_dict: dict[Any, Any] = {}
            for k, v in data.items():
                clean_key = cls.redact_text(k) if isinstance(k, str) else k
                if (
                    isinstance(k, str)
                    and cls._is_sensitive_key(k)
                    and v is not None
                    and not isinstance(v, bool)
                ):
                    if isinstance(v, (dict, list, tuple, set)):
                        redacted_dict[clean_key] = cls.redact_data(v, _depth + 1)
                    elif hasattr(v, "model_dump") and callable(v.model_dump):
                        redacted_dict[clean_key] = cls.redact_data(v.model_dump(), _depth + 1)
                    else:
                        redacted_dict[clean_key] = "[REDACTED]"
                else:
                    redacted_dict[clean_key] = cls.redact_data(v, _depth + 1)
            return redacted_dict
        if isinstance(data, list):
            return [cls.redact_data(item, _depth + 1) for item in data]
        if isinstance(data, tuple):
            return tuple(cls.redact_data(item, _depth + 1) for item in data)
        if isinstance(data, set):
            return {cls.redact_data(item, _depth + 1) for item in data}
        if hasattr(data, "model_dump") and callable(data.model_dump):
            return cls.redact_data(data.model_dump(), _depth + 1)
        return data


redaction_engine = RedactionEngine()
