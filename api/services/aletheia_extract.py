"""On-premises client of the attribute extraction model: it returns character offsets only, never a value
(docs/phase2/W5-scale-aletheia-spec.md section 6.6). SPINE STUB: lane B owns this file and fills it.

``target()`` answers None in the stub, so nothing can reach a model before lane B enforces the allowlist.
"""
from __future__ import annotations


class NotOnPremises(Exception):
    """The configured endpoint is not inside the customer network."""


def target() -> dict | None:
    return None


def allowed(base_url: str) -> tuple[bool, str]:
    raise NotImplementedError


def status() -> dict:
    raise NotImplementedError


def spans(texts: list[dict], targets: list[dict]) -> list[list[dict]]:
    raise NotImplementedError
