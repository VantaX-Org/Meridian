"""The signed SAP certification evidence pack of the installed version (sap-certification.md slice C15).

What a reviewer at SAP's Integration Certification Center, a Basis team or a security assessor asks for, in one zip:

==================================  ==================================================================================
``interface-register.json``         every SAP interface the build calls, with SAP's release state, source and the
                                    commit of SAP's release files the states were computed from (sap/interfaces.yaml)
``clean-core-policy.json``          the policies and the states each allows, the deployment default, how many systems
                                    of each type run under each policy, and which interfaces each policy allows
``interface-calls.json``            the call ledger (sap_interface_calls) summed per interface, state, system type
                                    and policy, and the count of calls a run made under ``released`` to anything the
                                    policy does not allow (zero when the guard held)
``authorisations/``                 the technical-user authorisation templates of this version (sap/authorisations.py
                                    via scripts/gen_auth_templates.py): the guide and one table per system type and
                                    role
``live-write-gate.json``            the static proof that every SAP write is reached only inside the live-write gate
                                    (docs/sap/certification/live-write-gate-coverage.json, made by the test's own
                                    scan), checked against the gate this version runs
``security-summary.json``           vulnerability counts of the dependency audits the diligence run recorded
``sbom/``, ``licences/``            the CycloneDX SBOMs and the licence tables (scripts/diligence_licences.py)
``load-architecture.md``            docs/load/architecture.md
==================================  ==================================================================================

Nothing from a customer beyond counts: no system name, id or host, no technical user, no run id, no record.

Signed like an evidence pack (api/services/evidence.py): ``manifest.json`` holds the SHA-256 and size of every file,
its canonical bytes are hashed and the hash is signed with the tenant's Ed25519 evidence key (api/services/signing.py)
under the tag ``meridian-certification/1``; ``signature.json`` and ``public_key.pem`` travel with it, and the audit
chain records the hash as ``certification.pack_built``. ``verify_bundle`` checks a zip off the box (the CLI
``scripts/certification_pack.py verify``); it trusts the key in the zip unless given the tenant's published key
(``GET /api/v1/evidence/keys/{id}/public.pem``).
"""
from __future__ import annotations

import hashlib
import io
import json
import os
import uuid
import zipfile
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Optional

from sqlalchemy import text

FORMAT = "meridian-certification/1"
TAG = b"meridian-certification/1\n"
ROOT = Path(__file__).resolve().parents[2]
FIXED = ("manifest.json", "signature.json", "public_key.pem")

# Files of the repository the pack carries as they are. The API image copies them (docker/Dockerfile.api.prod).
STATIC: dict[str, str] = {
    "live-write-gate-coverage.json": "docs/sap/certification/live-write-gate-coverage.json",
    "load-architecture.md": "docs/load/architecture.md",
    "sbom/python.cdx.json": "docs/diligence/sbom/python.cdx.json",
    "sbom/frontend.cdx.json": "docs/diligence/sbom/frontend.cdx.json",
    "licences/THIRD_PARTY_NOTICES.md": "THIRD_PARTY_NOTICES.md",
    "licences/licences-python.md": "docs/diligence/generated/licences-python.md",
    "licences/licences-npm.md": "docs/diligence/generated/licences-npm.md",
    "licences/licence-flags.txt": "docs/diligence/generated/licence-flags.txt",
}
AUDITS = "docs/diligence/generated"
AUTH_DOC = "docs/sap/authorisations.md"
AUTH_DIR = "docs/sap/auth"


def _sha(b: bytes) -> str:
    return hashlib.sha256(b).hexdigest()


def _json(obj: Any) -> bytes:
    return json.dumps(obj, indent=2, sort_keys=True, default=str).encode() + b"\n"


def canonical(obj: Any) -> bytes:
    from api.services.readiness_certificate import canonical as c

    return c(obj)


def _read(rel: str) -> bytes:
    p = ROOT / rel
    if not p.is_file():
        raise FileNotFoundError(f"{rel} is not in this installation; the image must carry it "
                                "(docker/Dockerfile.api.prod)")
    return p.read_bytes()


# ── parts ────────────────────────────────────────────────────────────────────────────────────────────────────────

def register_part() -> dict[str, Any]:
    from sap import interface_register as ir

    reg = ir.register()
    src = ir.release_extract()["source"]
    return {
        "release_state_source": {"repository": src["repository"], "commit": src["commit"],
                                 "committed_at": src.get("committed_at"), "licence": src.get("licence"),
                                 "files": src.get("files")},
        "interfaces": [{
            "id": e.id, "kind": e.kind, "systems": list(e.systems), "access": e.access, "state": e.state,
            "sap_files": ({"pce": e.sap.pce, "pub": e.sap.pub, "classification": e.sap.classification,
                           "function_group": e.sap.group} if e.sap else None),
            "successors": list(e.successors), "alternative": e.alternative, "prohibited": e.prohibited,
            "called": e.called, "guarded": e.guarded, "source": e.source, "unverified": e.unverified,
            "methods": list(e.methods), "paths": list(e.paths)} for e in reg.entries],
        "counts": _state_counts([e.state for e in reg.entries if e.called]),
    }


def _state_counts(states: list[str]) -> dict[str, int]:
    return {s: states.count(s) for s in sorted(set(states))}


def policy_part(session: Any, tenant_id: str) -> dict[str, Any]:
    from sap import interface_register as ir

    rows = session.execute(text(
        "SELECT system_type, interface_policy, count(*) FROM sap_systems WHERE tenant_id = CAST(:t AS uuid) "
        "GROUP BY system_type, interface_policy ORDER BY 1, 2"), {"t": str(tenant_id)}).fetchall()
    default = ir.resolve_policy(None)
    systems: dict[str, dict[str, int]] = {}
    for st, pol, n in rows:
        eff = ir.resolve_policy(pol)
        systems.setdefault(st or "", {}).setdefault(eff, 0)
        systems[st or ""][eff] += int(n)
    reg = ir.register()
    return {
        "policies": {p: sorted(ir.POLICY_STATES[p]) for p in ir.POLICIES},
        "prohibited_refused_except_under": "any",
        "deployment_default": default,
        "deployment_default_from": ir.POLICY_ENV if os.environ.get(ir.POLICY_ENV) else "built-in default",
        "systems_by_type_and_policy": systems,
        "allowed": {e.id: {p: ir.allowed(e, p) for p in ir.POLICIES} for e in reg.entries if e.called},
    }


def ledger_part(session: Any, tenant_id: str) -> dict[str, Any]:
    from sap import interface_register as ir

    rows = session.execute(text(
        "SELECT interface, kind, method, state, system_type, policy, count(DISTINCT run_id) AS runs, "
        "sum(calls) AS calls, sum(refused) AS refused, sum(errors) AS errors, min(first_at) AS first_at, "
        "max(last_at) AS last_at FROM sap_interface_calls WHERE tenant_id = CAST(:t AS uuid) "
        "GROUP BY interface, kind, method, state, system_type, policy ORDER BY 1, 3, 5, 6"),
        {"t": str(tenant_id)}).mappings().all()
    runs = session.execute(text(
        "SELECT run_kind, count(DISTINCT run_id) FROM sap_interface_calls WHERE tenant_id = CAST(:t AS uuid) "
        "GROUP BY run_kind ORDER BY 1"), {"t": str(tenant_id)}).fetchall()
    reg = ir.register()
    out, breaches = [], 0
    for r in rows:
        iface = reg.by_id.get(r["interface"])
        ok = ir.allowed(iface, r["policy"]) if r["policy"] in ir.POLICIES else False
        if not ok:
            breaches += int(r["calls"] or 0)
        out.append({"interface": r["interface"], "kind": r["kind"], "method": r["method"], "state": r["state"],
                    "system_type": r["system_type"], "policy": r["policy"], "runs": int(r["runs"]),
                    "calls": int(r["calls"] or 0), "refused": int(r["refused"] or 0), "errors": int(r["errors"] or 0),
                    "first_at": r["first_at"], "last_at": r["last_at"], "allowed_by_policy": ok})
    return {"runs_by_kind": {k: int(n) for k, n in runs}, "rows": out,
            "calls_not_allowed_by_their_policy": breaches,
            "note": "Sums over every stored run; technical users, systems and run ids are left out."}


def authorisation_files() -> tuple[list[tuple[str, bytes]], dict[str, int]]:
    """The generated templates as this version ships them (scripts/gen_auth_templates.py writes them from
    sap/authorisations.py; its --check, run by tests/sap/test_authorisations.py, keeps them current), and the count of
    distinct lines per status."""
    import csv

    files = [("authorisations/authorisations.md", _read(AUTH_DOC))]
    seen: dict[tuple[str, ...], str] = {}
    for p in sorted((ROOT / AUTH_DIR).glob("*.csv")):
        body = p.read_bytes()
        files.append((f"authorisations/{p.name}", body))
        for r in csv.DictReader(io.StringIO(body.decode())):
            key = (r["system_type"], r["role"], r["kind"], r["name"], r["field"], r["values"], r["scope"])
            seen[key] = "unverified" if "unverified" in (seen.get(key), r["status"]) else r["status"]
    if len(files) == 1:
        raise FileNotFoundError(f"{AUTH_DIR}/*.csv is not in this installation (docker/Dockerfile.api.prod)")
    vals = list(seen.values())
    return files, {"rows": len(vals), "cited": vals.count("cited"), "meridian": vals.count("meridian"),
                   "unverified": vals.count("unverified")}


def gate_part() -> dict[str, Any]:
    """The committed static proof and whether it describes the gate this version runs."""
    from api.services import live_write_gate as gate

    proof = json.loads(_read(STATIC["live-write-gate-coverage.json"]))
    senders_now = sorted(gate.SENDERS)
    policies_now = sorted(gate.POLICIES)
    return {"proof_file": "live-write-gate-coverage.json",
            "proof_matches_running_gate": proof.get("senders") == senders_now and
            proof.get("policies") == policies_now,
            "senders": senders_now, "policies": policies_now,
            "write_sites": proof.get("counts", {}).get("write_sites"),
            "write_sites_outside_gate": proof.get("counts", {}).get("outside_gate")}


def security_part() -> dict[str, Any]:
    """Vulnerability counts from the dependency audits of the diligence run (scripts/diligence_audit.sh)."""
    out: dict[str, Any] = {"source": AUDITS + " (scripts/diligence_audit.sh)"}
    pip = json.loads(_read(f"{AUDITS}/pip-audit.json"))
    deps = pip.get("dependencies") or []
    out["python"] = {"packages": len(deps), "vulnerabilities": sum(len(d.get("vulns") or []) for d in deps)}
    npm = {}
    for p in sorted((ROOT / AUDITS).glob("npm-audit-*-runtime.json")):
        meta = json.loads(p.read_text()).get("metadata") or {}
        name = p.name.removeprefix("npm-audit-").removesuffix("-runtime.json")
        npm[name] = {"vulnerabilities": meta.get("vulnerabilities"),
                     "dependencies": (meta.get("dependencies") or {}).get("prod")}
    out["npm_runtime"] = npm
    out["tests"] = {"security_proofs": "docs/diligence/security.md names the tests behind each control",
                    "live_write_gate": "tests/test_live_write_gate.py, tests/test_live_write_gate_coverage.py",
                    "interface_policy": "tests/sap/test_interface_policy.py, tests/sap/test_interface_register.py",
                    "authorisations": "tests/sap/test_authorisations.py"}
    return out


def _version() -> dict[str, Any]:
    from api.services.version import APP_VERSION

    return {"name": "Meridian", "version": APP_VERSION, "commit": os.environ.get("MERIDIAN_GIT_SHA") or None}


README = """Meridian SAP certification evidence pack

manifest.json    what the pack holds: the product version, a summary, and the SHA-256 and size of every file
signature.json   the Ed25519 signature over SHA-256(canonical manifest.json) with the tag meridian-certification/1
public_key.pem   the signing key; compare its fingerprint with the one the installation publishes
                 (GET /api/v1/evidence/keys)

Verify off the box:  python3 scripts/certification_pack.py verify pack.zip [--key public_key.pem]
The pack holds no customer data beyond counts. Author: NXT Jidoku.
"""


def collect(session: Any, tenant_id: str) -> tuple[dict[str, Any], list[tuple[str, bytes]]]:
    """The summary and the files of a pack (unsigned)."""
    reg = register_part()
    pol = policy_part(session, tenant_id)
    led = ledger_part(session, tenant_id)
    auth_files, auth_counts = authorisation_files()
    gate = gate_part()
    sec = security_part()
    files = [("README.txt", README.encode()), ("interface-register.json", _json(reg)),
             ("clean-core-policy.json", _json(pol)), ("interface-calls.json", _json(led)),
             ("live-write-gate.json", _json(gate)), ("security-summary.json", _json(sec)), *auth_files]
    files += [(name, _read(rel)) for name, rel in sorted(STATIC.items())]
    summary = {
        "interfaces": len(reg["interfaces"]), "interface_states": reg["counts"],
        "release_state_commit": reg["release_state_source"]["commit"],
        "deployment_policy": pol["deployment_default"], "systems_by_type_and_policy": pol["systems_by_type_and_policy"],
        "ledger_runs": led["runs_by_kind"], "calls_not_allowed_by_their_policy":
            led["calls_not_allowed_by_their_policy"],
        "authorisation_grants": auth_counts,
        "live_write_gate": {k: gate[k] for k in ("proof_matches_running_gate", "write_sites",
                                                 "write_sites_outside_gate")},
        "python_vulnerabilities": sec["python"]["vulnerabilities"],
    }
    return summary, files


def build(session: Any, tenant_id: str, actor: Any = None) -> tuple[dict[str, Any], bytes]:
    """Collect, sign and zip a pack; audited as ``certification.pack_built``. The caller commits.
    Returns ``(signature block, zip bytes)``."""
    from api.services import signing
    from api.services.purge import write_audit_row

    tid = str(tenant_id)
    summary, files = collect(session, tid)
    names = [n for n, _ in files]
    if len(set(names)) != len(names) or set(names) & set(FIXED):
        raise ValueError("pack file names must be unique and must not reuse a fixed name")
    manifest: dict[str, Any] = {"format": FORMAT, "pack_id": str(uuid.uuid4()),
                "built_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
                "product": _version(), "summary": summary,
                "files": [{"name": n, "sha256": _sha(b), "bytes": len(b)} for n, b in sorted(files)]}
    body = canonical(manifest)
    digest = _sha(body)
    sig, key_id, fp = signing.sign(session, tid, TAG, bytes.fromhex(digest))
    pub = signing.public_key_of(session, tid, key_id) or b""
    block = {"format": FORMAT, "pack_id": manifest["pack_id"], "algorithm": "ed25519", "manifest_sha256": digest,
             "signature": sig.hex(), "key_id": key_id, "key_fingerprint": fp}
    write_audit_row(session, tid, actor, "certification.pack_built", "certification_pack", manifest["pack_id"],
                    {"manifest_sha256": digest, "signature": sig.hex(), "key_fingerprint": fp,
                     "version": manifest["product"]["version"], "files": len(files)})
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr("manifest.json", body)
        z.writestr("signature.json", _json(block))
        z.writestr("public_key.pem", signing.pem(pub))
        for n, b in sorted(files):
            z.writestr(n, b)
    return block, buf.getvalue()


# ── verifying ────────────────────────────────────────────────────────────────────────────────────────────────────

def verify_bundle(data: bytes, public_key_pem: Optional[bytes] = None) -> dict[str, Any]:
    """Check a pack zip with nothing but the zip (and, better, the installation's published key): every file against
    the manifest, the manifest against the signed hash, the signature against the key."""
    from cryptography.hazmat.primitives import serialization
    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey

    from api.services import signing

    checks: list[dict[str, Any]] = []

    def check(name: str, ok: bool, detail: str = "") -> None:
        checks.append({"name": name, "ok": bool(ok), "detail": detail})

    from api.services import zip_guard

    try:
        zip_guard.check(data)
    except zip_guard.ZipRejected as e:
        return {"ok": False, "checks": [{"name": "zip", "ok": False, "detail": str(e)}]}
    try:
        z = zipfile.ZipFile(io.BytesIO(data))
        present = {i.filename: z.read(i.filename) for i in z.infolist()}
    except (zipfile.BadZipFile, KeyError) as e:
        return {"ok": False, "checks": [{"name": "zip", "ok": False, "detail": type(e).__name__}]}
    missing = [n for n in FIXED if n not in present]
    if missing:
        return {"ok": False, "checks": [{"name": "zip", "ok": False, "detail": "missing " + ", ".join(missing)}]}
    body, block = present["manifest.json"], json.loads(present["signature.json"])
    manifest = json.loads(body)
    digest = _sha(body)
    check("manifest_hash", digest == block.get("manifest_sha256") and canonical(manifest) == body,
          "" if digest == block.get("manifest_sha256") else "manifest.json does not hash to the signed value")
    pem_bytes = public_key_pem or present["public_key.pem"]
    try:
        key = serialization.load_pem_public_key(pem_bytes)
        raw = key.public_bytes(serialization.Encoding.Raw, serialization.PublicFormat.Raw) \
            if isinstance(key, Ed25519PublicKey) else b""
    except ValueError:
        raw = b""
    check("key_fingerprint", bool(raw) and signing.fingerprint(raw) == block.get("key_fingerprint"),
          "" if raw else "the key is not an Ed25519 public key")
    ok = bool(raw) and signing.verify(raw, TAG, bytes.fromhex(block.get("manifest_sha256", "")),
                                      bytes.fromhex(block.get("signature", "")))
    check("signature", ok, "" if ok else "the signature does not verify with the key")
    named = {f["name"]: f["sha256"] for f in manifest.get("files", [])}
    bad = sorted(n for n, h in named.items() if n not in present or _sha(present[n]) != h)
    extra = sorted(set(present) - set(named) - set(FIXED))
    check("files", not bad and not extra, "; ".join(x for x in (
        "changed or missing: " + ", ".join(bad) if bad else "", "not in the manifest: " + ", ".join(extra)
        if extra else "") if x))
    check("format", manifest.get("format") == FORMAT, manifest.get("format", ""))
    return {"ok": all(c["ok"] for c in checks), "checks": checks, "pack_id": manifest.get("pack_id"),
            "version": (manifest.get("product") or {}).get("version")}
