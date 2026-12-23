"""Rule packs: signed, data-free export and import of a tenant's rule set in layers
(docs/phase2/W5-scale-aletheia-spec.md section 8.5). SPINE STUB: signatures only; lane C owns this file and fills it.
"""
from __future__ import annotations

FORMAT, VERSION = "meridian.rule-pack", 1


def canonical(doc: dict) -> bytes:
    raise NotImplementedError


def guard(doc: dict, dictionary) -> dict:
    raise NotImplementedError


def build(session, tenant_id: str, *, pack_id: str, pack_version: str, name: str, description: str,
          layers: list[str], include: list[str]) -> dict:
    raise NotImplementedError


def sign(session, tenant_id: str, doc: dict) -> dict:
    raise NotImplementedError


def verify(session, tenant_id: str, doc: dict) -> dict:
    raise NotImplementedError


def current(session, tenant_id: str, layers: list[str]) -> dict:
    raise NotImplementedError


def diff(session, tenant_id: str, doc: dict) -> dict:
    raise NotImplementedError


def import_pack(session, tenant_id: str, doc: dict, actor, *, sections: list[str] | None = None) -> dict:
    raise NotImplementedError


def overrides(session, tenant_id: str, *, rule_id: str | None = None) -> list[dict]:
    raise NotImplementedError


def rule_layers(session, tenant_id: str, rule_id: str) -> dict:
    raise NotImplementedError
