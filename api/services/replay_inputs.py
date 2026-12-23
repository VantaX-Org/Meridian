"""The inputs of a check run, captured so the run can be replayed (migration 199, docs/phase2 section 9.2).

Spine stub: RunInputs is complete; capture and load belong to lane C.
"""
from __future__ import annotations

from dataclasses import dataclass


@dataclass
class RunInputs:
    modules: list[str]
    rule_set: str
    rule_files: dict[str, bytes]  # path relative to checks/rules -> content, for the run's modules
    shared_files: dict[str, bytes]  # value_lexicon.yaml, populations.yaml
    overrides: dict  # the governance dict passed to the runner
    generated_rules: list[dict]  # fs_rules
    reference_values: dict[str, list[str]]  # sorted
    config_frames: dict[str, list[dict]]  # live configuration tables the rules read
    suppressed_rules: list[str]
    suppressed_records: dict[str, list[str]]
    cost_model: dict
    as_of: str | None
    sap_utc_offset_seconds: int | None
    engine_version: str | None


def capture(session, tenant_id: str, version_id: str, inputs: RunInputs) -> str | None:
    """The bundle sha256."""
    raise NotImplementedError("replay_inputs.capture: lane C")


def load(session, tenant_id: str, sha256: str) -> RunInputs:
    raise NotImplementedError("replay_inputs.load: lane C")
