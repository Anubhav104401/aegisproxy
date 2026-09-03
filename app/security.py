"""Authentication, tenant resolution and PII redaction.

Two independent concerns that both sit in front of every request:

* **Who is calling** - API keys are stored only as SHA-256 hashes and
  compared in constant time, so a database read never exposes a usable
  credential and a timing side-channel cannot walk the key space.
* **What gets written down** - prompts flow through a redactor before
  anything is persisted to the history DB or the pointer previews.  A
  proxy accumulates the most sensitive corpus in the building; storing
  raw prompts by default is how that becomes a breach.
"""

from __future__ import annotations

import hashlib
import hmac
import re
import secrets
from dataclasses import dataclass
from typing import Any

import structlog

from app import storage
from app.config import Settings

logger = structlog.get_logger()

KEY_PREFIX = "agp_"


# =========================================================================
#  API keys
# =========================================================================


def hash_key(api_key: str) -> str:
    return hashlib.sha256(api_key.encode("utf-8")).hexdigest()


def generate_key() -> str:
    """Mint a new tenant key.  The plaintext is shown exactly once."""
    return f"{KEY_PREFIX}{secrets.token_urlsafe(32)}"


def constant_time_equals(left: str, right: str) -> bool:
    return hmac.compare_digest(left.encode("utf-8"), right.encode("utf-8"))


@dataclass
class Principal:
    """The authenticated caller for one request."""

    tenant_id: str = "default"
    name: str = "Default Workspace"
    plan: str = "unlimited"
    is_admin: bool = False
    authenticated: bool = False
    tenant: dict[str, Any] | None = None

    @property
    def rpm_limit(self) -> int:
        return int((self.tenant or {}).get("rpm_limit") or 0)

    @property
    def tpm_limit(self) -> int:
        return int((self.tenant or {}).get("tpm_limit") or 0)


ANONYMOUS = Principal()


def extract_key(headers: Any) -> str | None:
    """Pull an API key from Authorization: Bearer or X-API-Key."""
    auth = headers.get("authorization") or headers.get("Authorization")
    if auth and auth.lower().startswith("bearer "):
        return auth[7:].strip()
    direct = headers.get("x-api-key") or headers.get("X-API-Key")
    return direct.strip() if direct else None


def authenticate(headers: Any, settings: Settings) -> Principal:
    """Resolve the caller.

    Open mode (no ``ADMIN_API_KEY``, ``REQUIRE_AUTH`` false) returns the
    default workspace so local development needs no setup.  Any presented
    key is still honoured, so you can adopt multi-tenancy incrementally.
    """
    key = extract_key(headers)

    if key and settings.admin_api_key and constant_time_equals(key, settings.admin_api_key):
        return Principal(
            tenant_id="admin", name="Administrator", plan="admin",
            is_admin=True, authenticated=True,
        )

    if key:
        tenant = storage.get_tenant_by_key_hash(hash_key(key))
        if tenant:
            return Principal(
                tenant_id=tenant["tenant_id"],
                name=tenant.get("name", tenant["tenant_id"]),
                plan=tenant.get("plan", "free"),
                authenticated=True,
                tenant=tenant,
            )

    if settings.require_auth:
        return Principal(authenticated=False)

    return Principal(tenant=storage.get_tenant("default"))


def require_read(headers: Any, settings: Settings) -> bool:
    """Gate for observability data: history, analytics, prompt previews.

    Separate from :func:`require_admin` because reads and writes have
    different risk profiles, but tied to the same credential so operators
    have one thing to configure.

    Policy:

    * No ``ADMIN_API_KEY`` configured -> open. This is single-user local
      mode; requiring a key nobody has set would just break the console.
    * Key configured -> reads require it. Setting an admin key is the
      signal that this deployment is exposed, and the observability
      surface carries real prompt text, so it locks down by default rather
      than needing a second opt-in.
    * ``DASHBOARD_PUBLIC=true`` -> open regardless, for deployments that
      front the gateway with their own SSO proxy.
    """
    if not settings.admin_api_key:
        return True
    if settings.dashboard_public:
        return True
    return require_admin(headers, settings)


def require_admin(headers: Any, settings: Settings) -> bool:
    """Control-plane gate.

    With no ``ADMIN_API_KEY`` configured the control plane is open - correct
    for a laptop, and loudly documented as something to set in production.
    """
    if not settings.admin_api_key:
        return True
    key = extract_key(headers)
    return bool(key and constant_time_equals(key, settings.admin_api_key))


# =========================================================================
#  PII redaction
# =========================================================================

# Ordered most-specific first: an email must be matched before the bare
# number patterns can chew through its digits.
_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("EMAIL", re.compile(r"\b[\w.+-]+@[\w-]+\.[\w.-]{2,}\b")),
    ("URL", re.compile(r"\bhttps?://[^\s<>\"]{4,}")),
    ("JWT", re.compile(r"\beyJ[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{4,}")),
    ("API_KEY", re.compile(
        r"\b(?:sk|pk|rk|api|key|token|secret)[-_][A-Za-z0-9_-]{16,}\b", re.IGNORECASE
    )),
    ("AWS_KEY", re.compile(r"\bAKIA[0-9A-Z]{16}\b")),
    ("PRIVATE_KEY", re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----")),
    ("CREDIT_CARD", re.compile(r"\b(?:\d[ -]*?){13,19}\b")),
    ("SSN", re.compile(r"\b\d{3}-\d{2}-\d{4}\b")),
    ("IPV4", re.compile(r"\b(?:\d{1,3}\.){3}\d{1,3}\b")),
    # Requires real separators (or a + country code) so long order numbers
    # and IDs are not swept up as phone numbers.
    ("PHONE", re.compile(
        r"(?:\+\d{1,3}[ .-]?)?(?:\(\d{3}\)|\b\d{3})[ .-]\d{3}[ .-]\d{4}\b"
    )),
)


def _luhn(digits: str) -> bool:
    """Luhn check - keeps order numbers and long IDs out of the card bucket."""
    total, parity = 0, len(digits) % 2
    for i, char in enumerate(digits):
        value = int(char)
        if i % 2 == parity:
            value *= 2
            if value > 9:
                value -= 9
        total += value
    return total % 10 == 0


def redact(text: str | None, *, enabled: bool = True) -> tuple[str, dict[str, int]]:
    """Replace sensitive spans with ``[TYPE]`` markers.

    Returns the redacted text and a per-type hit count, which the dashboard
    surfaces so operators can see the redactor is actually doing something.
    """
    if not text or not enabled:
        return text or "", {}

    counts: dict[str, int] = {}
    out = text

    for label, pattern in _PATTERNS:
        def _sub(match: re.Match[str], label: str = label) -> str:
            value = match.group(0)
            if label == "CREDIT_CARD":
                digits = re.sub(r"\D", "", value)
                if not (13 <= len(digits) <= 19 and _luhn(digits)):
                    return value
            counts[label] = counts.get(label, 0) + 1
            return f"[{label}]"

        out = pattern.sub(_sub, out)

    return out, counts


def safe_preview(text: str | None, settings: Settings, limit: int = 240) -> str:
    """Redacted, truncated text safe to persist and display."""
    if not settings.store_prompt_previews:
        return ""
    cleaned, _ = redact(text, enabled=settings.redact_pii)
    return storage.preview(cleaned, limit)


__all__ = [
    "ANONYMOUS",
    "KEY_PREFIX",
    "Principal",
    "authenticate",
    "extract_key",
    "generate_key",
    "hash_key",
    "redact",
    "require_admin",
    "require_read",
    "safe_preview",
]
