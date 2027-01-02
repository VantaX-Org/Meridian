"""The text of a generated target rule, keyed so the interface can show it in the reader's language.

A generator writes ``msg("{field} is longer than {n} characters", field="MARA.MATNR", n=40)``: the value is the English
sentence (a ``str``, so every existing reader keeps working) and carries its catalogue key and values. ``keyed`` puts
them on the rule as ``message_key`` and ``message_params``; the interface renders the key through its catalogues
(frontend/lib/v2/i18n/{en,de,ja}.ts, ``ruleText`` in frontend/lib/v2/rule-text.ts). tests/test_rule_text_catalogue.py
fails when a key written here is missing from a catalogue. Keys use ICU placeholders only ({name}), no plural forms.
A value that is English text itself (a layout's format, a condition) is named in ``texts``: the interface looks it up
in the same catalogues before filling it in (``message_texts``).
"""
from __future__ import annotations

from typing import Any


class Msg(str):
    """An English message with its catalogue key and values."""

    key: str
    params: dict[str, str]
    texts: tuple[str, ...]

    def __new__(cls, key: str, params: dict[str, Any], texts: tuple[str, ...] = ()) -> "Msg":
        vals = {k: str(v) for k, v in params.items()}
        self = super().__new__(cls, key.format(**vals))
        self.key, self.params, self.texts = key, vals, tuple(texts)
        return self


def msg(key: str, texts: tuple[str, ...] = (), **params: Any) -> Msg:
    return Msg(key, params, texts)


def keyed(message: Any) -> dict[str, Any]:
    """{"message_key", "message_params"[, "message_texts"]} of a Msg; {} for a plain text (a curated rule's own
    message)."""
    if not isinstance(message, Msg):
        return {}
    return {"message_key": message.key, "message_params": dict(message.params),
            **({"message_texts": list(message.texts)} if message.texts else {})}
