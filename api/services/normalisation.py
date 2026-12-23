"""Normalisation, database side: unit table, templates and word list loaded for a cleaning run, and the screens'
reads and writes (docs/phase2/W2-semantic-spec.md section 9). The engine stays pure in standardisers.py and
country_normalisers.py. Spine stub; lane C fills the bodies. Migration 213.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from api.services.country_normalisers import UnitTable
    from api.services.purge import Actor
    from api.services.standardisers import Terms


@dataclass
class NormContext:
    units: "UnitTable | None"
    templates: list[dict]                  # active, most specific first
    terms: "dict[str, Terms]"              # language -> Terms
    language: str
    stats: dict = field(default_factory=dict)   # filled by the engine


def load_context(session, tenant_id: str, system_id: str | None) -> NormContext:
    raise NotImplementedError


def template_for(templates: list[dict], material_type: str, material_group: str | None, language: str) -> dict | None:
    raise NotImplementedError


def save_run(session, tenant_id: str, version_id: str, object_type: str, stats: dict) -> None:
    raise NotImplementedError


def list_terms(session, tenant_id: str, *, kind: str | None = None, status: str | None = None,
               language: str | None = None, q: str | None = None, limit: int = 50, after: str | None = None) -> dict:
    raise NotImplementedError


def propose_term(session, tenant_id: str, body: dict, actor: "Actor") -> dict:
    raise NotImplementedError


def decide_terms(session, tenant_id: str, ids: list[str], decision: str, actor: "Actor") -> dict:
    raise NotImplementedError


def list_templates(session, tenant_id: str, state: str | None = None) -> list[dict]:
    raise NotImplementedError


def save_template(session, tenant_id: str, body: dict, actor: "Actor", template_id: str | None = None) -> dict:
    raise NotImplementedError


def transition_template(session, tenant_id: str, template_id: str, to: str, actor: "Actor") -> dict:
    raise NotImplementedError


def preview_template(session, tenant_id: str, body: dict, version_id: str | None, sample: int = 20) -> list[dict]:
    raise NotImplementedError


def learn(session, tenant_id: str) -> dict:
    raise NotImplementedError


def term_impact(session, tenant_id: str, term_id: str) -> dict:
    raise NotImplementedError


def conformance(session, tenant_id: str, version_id: str | None, object_type: str) -> dict | None:
    raise NotImplementedError
