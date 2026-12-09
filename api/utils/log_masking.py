"""Log scrubbing: secrets and personal data never reach stdout, whatever the caller logged.

``MaskingFilter`` runs on the root handler (``configure_logging``): it renders the message and any traceback,
masks what matches below and stores the result back on the record. Pattern based, so it is a safety net, not
a licence to log secrets: callers must still keep credentials and record values out of messages.
"""
from __future__ import annotations

import logging
import re

_PATTERNS: tuple[tuple[re.Pattern[str], str], ...] = (
    # Authorization / Bearer values and JWTs (three base64url parts).
    (re.compile(r"(?i)\b(bearer|basic)\s+[A-Za-z0-9._~+/=-]{8,}"), r"\1 ****"),
    (re.compile(r"\beyJ[A-Za-z0-9_-]{5,}\.[A-Za-z0-9_-]{5,}\.[A-Za-z0-9_-]*"), "****jwt****"),
    # Meridian API keys: mk_<prefix>.<secret>.
    (re.compile(r"\bmk_[A-Za-z0-9]+\.[A-Za-z0-9_-]{8,}"), "mk_****"),
    # key=value / "key": "value" for secret-named keys.
    (re.compile(r"""(?ix)(["']?(?:password|passwd|secret|api[_-]?key|private[_-]?key|access[_-]?token|refresh[_-]?token
                         |client[_-]?secret|token|authorization)["']?\s*[:=]\s*)(["']?)[^\s,"'&;}]+"""), r"\1\2****"),
    # user:password@host in URLs.
    (re.compile(r"(?i)\b([a-z][a-z0-9+.-]*://[^\s/:@]+):[^\s/@]+@"), r"\1:****@"),
    # E-mail addresses keep the first letter and the domain.
    (re.compile(r"\b([A-Za-z0-9])[A-Za-z0-9._%+-]*@([A-Za-z0-9.-]+\.[A-Za-z]{2,})\b"), r"\1***@\2"),
)


def mask(text: str) -> str:
    """``text`` with every secret and e-mail address replaced by a placeholder."""
    for pattern, repl in _PATTERNS:
        text = pattern.sub(repl, text)
    return text


class MaskingFilter(logging.Filter):
    def filter(self, record: logging.LogRecord) -> bool:
        try:
            record.msg = mask(record.getMessage())
            record.args = None
            if record.exc_info:
                record.exc_text = mask(logging.Formatter().formatException(record.exc_info))
                record.exc_info = None
            elif record.exc_text:
                record.exc_text = mask(record.exc_text)
        except Exception:  # a broken log call must never break the request
            record.msg, record.args = "[log message withheld: could not be masked]", None
        return True
