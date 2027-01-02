"""The one gate in front of every model call (CLAUDE.md principle 2; security review finding M1).

Every prompt reaches a model through ``llm.provider.invoke_gated``, which calls ``check`` first; the safe_invoke
helpers all route through it, and tests/test_llm_gate.py fails when any module outside llm/provider.py calls a model
client itself or imports a provider SDK.

``check`` is deterministic: it splits the prompt into tokens and refuses it when a token has the shape of a record
value that no count, shape or sentence carries: an e-mail address, an IBAN, or a run of nine or more digits (SAP
keys in internal format, tax, ID and account numbers). A token written only in the mask alphabet of
api/services/prompt_shapes.py (A, a, 9, ~, ?, punctuation) is a shape, not a value, and passes. The shapes are the ones api/utils/pii_fields.py already
uses to mark a personal column. A refused prompt is not sent; the safe_invoke helpers then return None and the
caller takes its deterministic path, as for any model failure (the circuit breaker does not count a refusal).

Every call is logged on ``meridian.llm.gate``: caller module, model, prompt size and sha256, verdict. The prompt
text itself is never logged. A refusal also writes an llm_audit_log row (skip_reason ``raw_value_refused``) when
the tenant is known.

The only caller allowed to send record text is the on-premises attribute extraction client
(api/services/aletheia_extract.py), which proves its endpoint is inside the customer network before every call; it
passes ``records_on_premises=True`` and the gate accepts that flag from that module alone.
"""
from __future__ import annotations

import hashlib
import logging
import re
import sys
from typing import Any

from api.utils.pii_fields import RECORD_VALUE_SHAPES

logger = logging.getLogger("meridian.llm.gate")

# Modules that may send record text, each to an endpoint it has proved is on premises before the call.
ON_PREMISES_CALLERS = frozenset({"api.services.aletheia_extract"})

_TOKEN_SPLIT = re.compile(r"[\s\"'`,;()\[\]{}<>|=\\]+")


def _mask_alphabet() -> frozenset[str]:
    from api.services.fix_drafter import _PUNCT

    return frozenset("Aa9~?") | frozenset(_PUNCT)


class RawValueRefused(Exception):
    """The prompt carries a record value; it was not sent to the model."""


def prompt_text(messages: Any) -> str:
    """The text of a prompt in any form a caller passes: a string, role dicts, or LangChain message objects."""
    if isinstance(messages, str):
        return messages
    if isinstance(messages, (list, tuple)):
        parts = []
        for m in messages:
            content = m.get("content", "") if isinstance(m, dict) else getattr(m, "content", m)
            parts.append(content if isinstance(content, str) else str(content))
        return "\n".join(parts)
    return str(getattr(messages, "content", messages))


def raw_values(text: str) -> list[str]:
    """The record-value kinds found in ``text`` (empty: none). Kinds only: the matching token is never returned."""
    found: list[str] = []
    masks = _mask_alphabet()
    for token in _TOKEN_SPLIT.split(text):
        token = token.strip(".:")
        if not token or set(token) <= masks:
            continue
        for kind, pattern in RECORD_VALUE_SHAPES.items():
            if kind not in found and pattern.match(token):
                found.append(kind)
    return found


def caller_module(skip: tuple[str, ...] = ("llm.", "concurrent.", "asyncio.", "threading")) -> str:
    """The module of the nearest frame outside llm/ and the thread machinery: who asked for this model call."""
    frame = sys._getframe(1)
    while frame is not None:
        name = str(frame.f_globals.get("__name__", ""))
        if name and not name.startswith(skip) and name != "llm":
            return name
        frame = frame.f_back  # type: ignore[assignment]
    return "unknown"


def _audit_refusal(caller: str, model: str, digest: str) -> None:
    try:
        from api.middleware.tenant import get_current_tenant_id

        tenant_id = get_current_tenant_id()
        if not tenant_id:
            return
        from api.utils.llm_logger import log_llm_call

        log_llm_call(str(tenant_id), caller, f"refused:{digest}", model, 0, 0, False,
                     deterministic_hit=True, skip_reason="raw_value_refused")
    except Exception:  # noqa: BLE001 - the refusal stands whether or not the row is written
        logger.warning("llm gate: refusal audit row not written")


def check(messages: Any, *, caller: str, model: str = "", records_on_premises: bool = False) -> None:
    """Log the call and raise RawValueRefused when the prompt carries a record value (see the module docstring)."""
    text = prompt_text(messages)
    digest = hashlib.sha256(text.encode("utf-8", "replace")).hexdigest()
    if records_on_premises:
        if caller not in ON_PREMISES_CALLERS:
            logger.warning("llm call refused caller=%s model=%s chars=%d sha256=%s reason=records_on_premises "
                           "not allowed for this caller", caller, model, len(text), digest)
            _audit_refusal(caller, model, digest)
            raise RawValueRefused(f"{caller} may not send record text to a model")
        logger.info("llm call caller=%s model=%s chars=%d sha256=%s verdict=sent records=on-premises",
                    caller, model, len(text), digest)
        return
    kinds = raw_values(text)
    if kinds:
        logger.warning("llm call refused caller=%s model=%s chars=%d sha256=%s reason=%s",
                       caller, model, len(text), digest, "; ".join(kinds))
        _audit_refusal(caller, model, digest)
        raise RawValueRefused(f"prompt from {caller} carries a record value ({', '.join(kinds)}); not sent")
    logger.info("llm call caller=%s model=%s chars=%d sha256=%s verdict=sent", caller, model, len(text), digest)
