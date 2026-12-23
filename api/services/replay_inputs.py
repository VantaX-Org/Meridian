"""The inputs of a check run, captured so the run can be replayed (migration 199, docs/phase2 section 9.2).

A bundle is canonical JSON (sorted keys, bytes as base64), gzipped with mtime 0, stored once per tenant at
``rulepacks/<tenant>/<sha256>.json.gz`` in the uploads bucket. The sha256 is taken over the canonical JSON, not
over the gzip, so it does not depend on the zlib build.
"""
from __future__ import annotations

import base64
import gzip
import hashlib
import json
import logging
from dataclasses import asdict, dataclass

from sqlalchemy import text

logger = logging.getLogger("meridian.replay_inputs")

_BYTES_FIELDS = ("rule_files", "shared_files")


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


def object_key(tenant_id: str, sha256: str) -> str:
    return f"rulepacks/{tenant_id}/{sha256}.json.gz"


def canonical(inputs: RunInputs) -> bytes:
    d = asdict(inputs)
    for f in _BYTES_FIELDS:
        d[f] = {k: base64.b64encode(v).decode("ascii") for k, v in d[f].items()}
    return json.dumps(d, sort_keys=True, separators=(",", ":"), ensure_ascii=False, default=str).encode("utf-8")


def _decode(raw: bytes) -> RunInputs:
    d = json.loads(raw.decode("utf-8"))
    for f in _BYTES_FIELDS:
        d[f] = {k: base64.b64decode(v) for k, v in d[f].items()}
    return RunInputs(**d)


def capture(session, tenant_id: str, version_id: str, inputs: RunInputs) -> str | None:
    """The bundle sha256, or None when replay is off or the bundle could not be kept. Never raises: a run goes on
    without a bundle, and its replay then says its inputs were reconstructed."""
    from api.config import settings
    if not settings.replay:
        return None
    try:
        from api.services import storage
        raw = canonical(inputs)
        sha = hashlib.sha256(raw).hexdigest()
        key = object_key(str(tenant_id), sha)
        known = session.execute(text(
            "SELECT 1 FROM run_input_bundles WHERE tenant_id = CAST(:t AS uuid) AND sha256 = :s"),
            {"t": str(tenant_id), "s": sha}).scalar()
        if not known:  # equal inputs are stored once; the object goes up before the row that points at it
            blob = gzip.compress(raw, compresslevel=6, mtime=0)
            storage.upload_file(settings.minio_bucket_uploads, key, blob, "application/gzip")
            session.execute(text("""
                INSERT INTO run_input_bundles (tenant_id, sha256, object_key, bytes, rule_set, engine_version)
                VALUES (CAST(:t AS uuid), :s, :k, :n, :rs, :ev) ON CONFLICT (tenant_id, sha256) DO NOTHING"""),
                {"t": str(tenant_id), "s": sha, "k": key, "n": len(blob), "rs": inputs.rule_set,
                 "ev": inputs.engine_version})
        session.execute(text(
            "UPDATE analysis_versions SET metadata = COALESCE(metadata, '{}'::jsonb) "
            "|| jsonb_build_object('input_bundle', CAST(:s AS text)) WHERE id = CAST(:v AS uuid) "
            "AND tenant_id = CAST(:t AS uuid)"), {"s": sha, "v": str(version_id), "t": str(tenant_id)})
        return sha
    except Exception as e:
        from checks.base import reraise_soft_limit
        reraise_soft_limit(e)
        logger.warning("run input bundle for %s not kept: %s", version_id, e)
        return None


def load(session, tenant_id: str, sha256: str) -> RunInputs:
    from api.config import settings
    from api.services import storage
    key = session.execute(text(
        "SELECT object_key FROM run_input_bundles WHERE tenant_id = CAST(:t AS uuid) AND sha256 = :s"),
        {"t": str(tenant_id), "s": sha256}).scalar()
    if key is None:
        raise FileNotFoundError(f"no input bundle {sha256[:12]} for this tenant")
    raw = gzip.decompress(storage.download_file(settings.minio_bucket_uploads, key))
    if hashlib.sha256(raw).hexdigest() != sha256:
        raise ValueError(f"input bundle {sha256[:12]} does not match its digest")
    return _decode(raw)
