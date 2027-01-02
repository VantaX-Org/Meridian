"""Extracted records for Meridian's own Aletheia engine sidecar, and the object-access filter on what comes back.

Owner decision (5 Dec 2026, "It's all on premise"): a run's records may go to the self-hosted engine sidecar, for
every object including SuccessFactors and ECC HCM. They never go to an external or vendor LLM; prompts to a language
model stay aggregate-only (api/services/assistant.py rewords facts it is given and nothing else).

How a run reaches the engine: the worker writes one JSON Lines file per object into the tenant's own folder of the
engine's data directory (ALETHEIA_RECORDS_DIR/<tenant id>, the `aletheia_data` volume the sidecar reads at
/data/records/<tenant id>). That folder is the data folder of the tenant's own engine tenant
(api/services/aletheia_engine._tenant), so the engine never reads one tenant's records into another's fact graph.
Files written before 0.0.858 sat flat at the top of the directory (``<tenant>__<object>.jsonl``). They are listed
until re-sent, and moved into the tenant's folder (migrate_legacy) before the tenant's next write and before its engine
tenant is pointed at the folder, so no record file is lost on the upgrade.
The first line is a manifest (tenant, object, run id, record count, run date); each further line is one record
keyed as the check engine keys it, prefixed with its object (``material_master:MATNR=000000000000000001``) so the
object-access filter resolves it. A new run of the same object replaces the file, which changes the engine's data
signature: it re-analyses, and its standing answers are re-checked against the new extract (stand, revised or
withdrawn).

ponytail: the engine (cortex0 1.7.0) has no reader for these files yet; its fact graph is built from billing
extracts, KPIs and the taught lexicon only. Until an engine release reads records, the file changes the signature
(re-analysis, standing re-check) but adds no record facts. Upgrade: an engine-side reader for *.jsonl in data_dir.

Env: ALETHEIA_RECORDS_DIR (worker side; unset = nothing is written), ALETHEIA_RECORDS_ENGINE_DIR (the same folder
as the engine sees it, default /data/records), ALETHEIA_RECORD_SEND_OFF (comma list of objects not to send;
default empty = every object is sent), ALETHEIA_RECORDS_MAX (records per object per run, default 500000).
"""
from __future__ import annotations

import json
import os
import re
from datetime import datetime, timezone
from typing import Any, Optional

MANIFEST = "manifest"


def records_dir() -> str:
    return os.environ.get("ALETHEIA_RECORDS_DIR") or ""


def engine_dir() -> str:
    return os.environ.get("ALETHEIA_RECORDS_ENGINE_DIR") or "/data/records"


def max_records() -> int:
    try:
        return max(1, int(os.environ.get("ALETHEIA_RECORDS_MAX") or 500_000))
    except ValueError:
        return 500_000


def send_off() -> frozenset[str]:
    return frozenset(m.strip() for m in (os.environ.get("ALETHEIA_RECORD_SEND_OFF") or "").split(",") if m.strip())


def send_enabled(module: str) -> bool:
    """The per-object switch: on for every object unless listed in ALETHEIA_RECORD_SEND_OFF."""
    return module not in send_off()


def _safe(name: object) -> str:
    return re.sub(r"[^A-Za-z0-9_\-]", "_", str(name or "").strip())


def tenant_folder(tenant_id: object) -> str:
    """The tenant's own folder name under the records directory. Raises NoTenant without a tenant."""
    from api.services.aletheia_engine import NoTenant

    safe = _safe(tenant_id)
    if not safe.strip("_"):
        raise NoTenant("Aletheia records without a tenant")
    return safe


def _path(tenant_id: str, module: str) -> str:
    return os.path.join(records_dir(), tenant_folder(tenant_id), f"{_safe(module)}.jsonl")


def _legacy_files(tenant_id: str) -> list[str]:
    """This tenant's record files as releases before 0.0.858 wrote them: flat ``<tenant>__<object>.jsonl`` at the top of
    the records directory, every tenant in one folder that the one engine tenant read."""
    d = records_dir()
    prefix = _safe(f"{tenant_id}__")
    if not d or not os.path.isdir(d):
        return []
    out = []
    for name in sorted(os.listdir(d)):
        path = os.path.join(d, name)
        if name.startswith(prefix) and name.endswith(".jsonl") and os.path.isfile(path):
            m = read_manifest(path)
            if m and str(m.get("tenant_id")) == str(tenant_id):
                out.append(path)
    return out


def migrate_legacy(tenant_id: str) -> int:
    """Move this tenant's pre-0.0.858 flat files into its own folder, so no record file is lost when its engine
    tenant is pointed at that folder. A file already in the folder was written later and wins; the flat copy is then
    dropped. Returns how many files were moved. Safe when two workers migrate at once: a file another worker has
    already moved or dropped since the listing is skipped."""
    moved = 0
    for path in _legacy_files(tenant_id):
        m = read_manifest(path)
        if m is None or str(m.get("tenant_id")) != str(tenant_id):
            continue  # gone since the listing (another worker moved it), or not this tenant's
        dest = _path(tenant_id, str(m.get("module") or ""))
        try:
            if os.path.exists(dest):
                os.remove(path)
                continue
            os.makedirs(os.path.dirname(dest), exist_ok=True)
            os.replace(path, dest)
        except FileNotFoundError:
            continue  # another worker moved or dropped it in between
        moved += 1
    return moved


def read_manifest(path: str) -> Optional[dict]:
    try:
        with open(path, encoding="utf-8") as f:
            head = json.loads(f.readline() or "{}")
    except (OSError, ValueError):
        return None
    return head if head.get("kind") == MANIFEST else None


def write_run(tenant_id: str, version_id: str, module: str, rows: list[dict], keys: list[str],
              run_at: Optional[str] = None) -> dict:
    """Write one run's records of one object for the engine. Returns what was done: sent with a count, or skipped
    with a reason (not_configured, switched_off, older_run, no_records). Replaces the previous run's file atomically;
    an older run never overwrites a newer one."""
    base = {"tenant_id": tenant_id, "module": module, "version_id": version_id}
    tenant_folder(tenant_id)  # refuses a call without a tenant
    if not records_dir():
        return {**base, "status": "skipped", "reason": "not_configured"}
    if not send_enabled(module):
        return {**base, "status": "skipped", "reason": "switched_off"}
    if not rows:
        return {**base, "status": "skipped", "reason": "no_records"}
    migrate_legacy(tenant_id)  # before this write, and before the engine tenant is pointed at the folder
    path = _path(tenant_id, module)
    prev = read_manifest(path)
    if prev and run_at and prev.get("run_at") and str(prev["run_at"]) > run_at and prev.get("version_id") != version_id:
        return {**base, "status": "skipped", "reason": "older_run"}
    capped = rows[:max_records()]
    manifest = {"kind": MANIFEST, **base, "records": len(capped), "total": len(rows), "run_at": run_at,
                "written_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
                "engine_path": os.path.join(engine_dir(), tenant_folder(tenant_id), os.path.basename(path))}
    os.makedirs(os.path.dirname(path), exist_ok=True)
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        f.write(json.dumps(manifest) + "\n")
        for key, row in zip(keys, capped):
            f.write(json.dumps({"record_key": f"{module}:{key}", "module": module, "values": row}, default=str) + "\n")
    os.replace(tmp, path)
    return {**base, "status": "sent", "records": len(capped), "total": len(rows), "run_at": run_at,
            "written_at": manifest["written_at"]}


def sent(tenant_id: str) -> list[dict]:
    """The manifests of the objects this tenant last sent, newest first (empty when nothing is configured). The
    tenant's own folder is read, plus its pre-0.0.858 flat files not yet moved there; a manifest naming another
    tenant is left out."""
    if not records_dir():
        return []
    d = os.path.join(records_dir(), tenant_folder(tenant_id))
    paths = [os.path.join(d, n) for n in sorted(os.listdir(d)) if n.endswith(".jsonl")] if os.path.isdir(d) else []
    by_module: dict[str, dict] = {}
    for path in paths + _legacy_files(tenant_id):  # the folder first: its file is the newer one
        m = read_manifest(path)
        if m and str(m.get("tenant_id")) == str(tenant_id):
            by_module.setdefault(str(m.get("module")), {k: v for k, v in m.items() if k not in ("kind", "engine_path")})
    return sorted(by_module.values(), key=lambda m: str(m.get("written_at") or ""), reverse=True)


def register_engine_tenant(tenant_id: str) -> bool:
    """Point this tenant's engine tenant at the tenant's own records folder (POST /api/tenants replaces the tenant's
    config), so a new extract changes its data signature. Needs the token; False when the engine did not accept it."""
    from api.services import aletheia_engine as engine

    if records_dir():
        migrate_legacy(tenant_id)  # the folder must hold every file before the engine tenant reads only it
    res = engine._call("/api/tenants", {"id": engine._tenant(tenant_id), "name": "Meridian",
                                        "data_dir": os.path.join(engine_dir(), tenant_folder(tenant_id))})
    return res is not None


# ── the object-access filter on engine answers ───────────────────────────────

_TOKEN = re.compile(r"[A-Za-z][A-Za-z0-9_\-]*(?::[^\s,;)\]]+)?")


def modules_in(value: Any) -> set[str]:
    """Every object a value names: a module id, a "module:..." record key or a check id, anywhere in its strings."""
    from api.services.object_access import module_of

    found: set[str] = set()
    if isinstance(value, dict):
        for v in value.values():
            found |= modules_in(v)
    elif isinstance(value, list):
        for v in value:
            found |= modules_in(v)
    elif isinstance(value, str):
        for tok in _TOKEN.findall(value):
            m = module_of(tok)
            if m:
                found.add(m)
    return found


def filter_items(items: list, allowed: Optional[frozenset[str]]) -> list:
    """`items` without any that names an object outside `allowed` (None: every object, nothing dropped).

    ponytail: matches object ids, record keys and check ids in the item's text; an answer the engine derived from
    an object's records without naming the object or a key is not caught. Upgrade: the engine tags each fact with
    the record file it came from."""
    if allowed is None:
        return list(items)
    return [i for i in items if modules_in(i) <= allowed]


def filter_proof(proof: dict, allowed: Optional[frozenset[str]]) -> dict:
    """A fact-graph answer (the engine's Proof) for a caller who reads only `allowed`. Facts of other objects are
    dropped; when any were dropped, or the answer text names another object, the answer is withheld, since it
    rests on what the caller may not read."""
    if allowed is None:
        return {**proof, "withheld": False}
    facts = proof.get("facts_retrieved") or []
    kept = filter_items(facts, allowed)
    foreign = len(kept) < len(facts) or not modules_in(proof.get("answer") or "") <= allowed
    # every other list of the proof that can carry a fact's id or words: retrieval scores, the ranking, derivations,
    # contradictions and the degraded notes (main line: "withheld: <narrative>" names the conflicting sources)
    out = {**proof, "facts_retrieved": kept, "withheld": foreign,
           **{k: filter_items(proof.get(k) or [], allowed)
              for k in ("derived_facts", "retrieval", "ranking", "contradictions", "degraded", "derivation_paths")}}
    if foreign:
        out.update(answer=None, paths=[], basis=[], ranking_scores={}, shelf_life=None, external_context=None)
    return out
