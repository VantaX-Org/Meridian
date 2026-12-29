"""Values that may go into a log line in place of record keys and email addresses."""
from __future__ import annotations

import hashlib


def key_ref(key: object) -> str:
    """A 12-character SHA-256 prefix of an SAP record key: enough to match two log lines, not to read the key."""
    return hashlib.sha256(str(key).encode()).hexdigest()[:12]


def mask_email(addr: object) -> str:
    """First character, ``***`` and the domain: ``a***@example.com``. Anything that is not an address becomes ``***``."""
    s = str(addr or "")
    local, at, domain = s.partition("@")
    return f"{local[:1]}***@{domain}" if at and local and domain else "***"
