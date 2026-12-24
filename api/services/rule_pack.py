"""Signed rule packs and organisational layers (docs/phase2/W5-scale-aletheia-spec.md section 8).

A pack is one canonical JSON file: the layers, the rule toggles and promotions, the authored rules, the layer entries,
the policy packs applied and the record contracts of a tenant, signed with Ed25519. Import verifies the signature against
the keys the importing tenant trusts, shows a diff, and applies only the sections asked for. The data guard keeps record
keys, samples, evidence and value lists of sensitive or key fields out of the file, and refuses a file that carries
anything outside the schema. Never writes to SAP.

Sync over a Session whose tenant (app.tenant_id) is set; the routes call it through ``db.run_sync``. The policy section
needs async ``policy_packs`` functions, so ``build`` takes it as an argument and ``import_pack`` returns it for the route
to apply.
"""
from __future__ import annotations

import base64
import copy
import hashlib
import json
import uuid
from typing import Any

from sqlalchemy import text

from api.services import config_bundle

FORMAT, VERSION = "meridian.rule-pack", 1
SECTIONS = config_bundle.PACK_SECTIONS

_TOP = {"format", "version", "pack", "sections", "guard", "signature"}
_PACK = {"id", "version", "name", "description", "created_at", "engine_version", "catalogue", "layers"}
_SIG = {"alg", "signer", "key_id", "public_key", "signed_sha256", "value"}
_ITEM: dict[str, set[str]] = {
    "layers": {"kind", "code", "name", "countries"},
    "toggles": {"rule_id", "module", "enabled", "severity"},
    "promotions": {"rule_id", "module"},
    "authored_rules": {"rule_id", "module", "body", "kind", "needs_values"},
    "entries": {"layer", "rule_id", "action", "severity", "body", "note", "needs_values"},
    "record_contracts": {"name", "module", "record_contract"},
}
_POLICY = {"applied", "gates"}
_GATE = {"pack_id", "class_id", "min_severity"}
# keys that would carry records or evidence through a rule body
_RECORDLIKE = {"samples", "sample", "evidence", "record_keys", "record_key", "examples", "test_records", "failing_records",
               "field_values", "counts"}
_LIST_KEYS = ("allowed", "allowed_values", "values", "reference_values")
_ONLY_A_LIST = {"domain_value_check", "referential_check"}  # nothing without the list
SEVERITIES = ("critical", "high", "medium", "low", "info")


class PackError(ValueError):
    """The pack cannot be used; ``errors`` are sentences for the 422 answer."""

    def __init__(self, errors: list[str]):
        super().__init__("; ".join(errors))
        self.errors = errors


class PackUntrusted(PermissionError):
    """The pack is unsigned, tampered with, or signed by a key the tenant does not trust."""

    def __init__(self, reason: str, verdict: dict):
        super().__init__(reason)
        self.verdict = verdict


# ── canonical form, signing, verification ───────────────────────────────────────────────────────────────────────

def canonical(doc: dict) -> bytes:
    """The bytes a signature covers: the document without its ``signature`` member, as the Wave 1 replay artefact does."""
    body = {k: v for k, v in doc.items() if k != "signature"}
    return json.dumps(body, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode("utf-8")


def key_id_of(public_key_b64: str) -> str:
    return hashlib.sha256(base64.b64decode(public_key_b64)).hexdigest()[:16]


def _t(tenant_id) -> dict:
    return {"t": str(tenant_id)}


def own_key(session, tenant_id: str, *, create: bool = True) -> dict | None:
    """``{key_id, public_key}`` of the tenant's own pack key, made (private half encrypted, never returned) on first use."""
    from cryptography.hazmat.primitives import serialization
    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

    row = session.execute(text("SELECT key_id, public_key FROM pack_signing_keys WHERE tenant_id = CAST(:t AS uuid)"),
                          _t(tenant_id)).mappings().first()
    if row or not create:
        return dict(row) if row else None
    from api.utils.crypto import get_llm_encryptor

    sk = Ed25519PrivateKey.generate()
    raw = sk.private_bytes(serialization.Encoding.Raw, serialization.PrivateFormat.Raw, serialization.NoEncryption())
    pub = base64.b64encode(sk.public_key().public_bytes(serialization.Encoding.Raw, serialization.PublicFormat.Raw)).decode()
    session.execute(text("INSERT INTO pack_signing_keys (tenant_id, key_id, public_key, private_key_enc) "
                         "VALUES (CAST(:t AS uuid), :k, :p, :e) ON CONFLICT (tenant_id) DO NOTHING"),
                    {"t": str(tenant_id), "k": key_id_of(pub), "p": pub,
                     "e": get_llm_encryptor().encrypt(base64.b64encode(raw).decode())})
    return own_key(session, tenant_id, create=False)


def sign(session, tenant_id: str, doc: dict) -> dict:
    """The document with a tenant signature over its canonical bytes."""
    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

    from api.utils.crypto import get_llm_encryptor

    k = own_key(session, tenant_id)
    assert k is not None  # created on first use
    enc = session.execute(text("SELECT private_key_enc FROM pack_signing_keys WHERE tenant_id = CAST(:t AS uuid)"),
                          _t(tenant_id)).scalar_one()
    sk = Ed25519PrivateKey.from_private_bytes(base64.b64decode(get_llm_encryptor().decrypt(enc)))
    data = canonical(doc)
    return {**{x: v for x, v in doc.items() if x != "signature"},
            "signature": {"alg": "Ed25519", "signer": "tenant", "key_id": k["key_id"], "public_key": k["public_key"],
                          "signed_sha256": hashlib.sha256(data).hexdigest(),
                          "value": base64.b64encode(sk.sign(data)).decode()}}


def sha256_of(doc: dict) -> str:
    return hashlib.sha256(canonical(doc)).hexdigest()


def verify(session, tenant_id: str, doc: dict) -> dict:
    """``{signer, key_id, verified, reason, code}``; ``code`` is None when verified, else one of ``unsigned``, ``tampered``,
    ``vendor_invalid``, ``unknown_signer``, ``key_mismatch``, ``untrusted_key``, ``unreadable``. Verified only when the signature holds over the canonical bytes and the
    signer is the vendor or a key this tenant trusts (its own, or one an administrator added)."""
    from cryptography.exceptions import InvalidSignature
    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey

    sig = doc.get("signature")
    if not isinstance(sig, dict) or not sig.get("value"):
        return {"signer": "none", "key_id": None, "verified": False, "reason": "The pack is not signed.", "code": "unsigned"}
    signer, kid = sig.get("signer"), sig.get("key_id")
    out = {"signer": signer if signer in ("vendor", "tenant") else "none", "key_id": kid, "verified": False, "code": None}
    data = canonical(doc)
    try:
        value = base64.b64decode(sig["value"])
        if sig.get("signed_sha256") != hashlib.sha256(data).hexdigest():
            return {**out, "reason": "The pack was changed after it was signed.", "code": "tampered"}
        if signer == "vendor":
            from api.middleware import licence_keys

            ok = licence_keys.verify(value, data)
            return {**out, "verified": ok, "reason": None if ok else "The vendor signature does not verify.",
                         "code": None if ok else "vendor_invalid"}
        if signer != "tenant":
            return {**out, "reason": "The signer is not known.", "code": "unknown_signer"}
        pub = sig.get("public_key") or ""
        if key_id_of(pub) != kid:
            return {**out, "reason": "The key id does not match the public key.", "code": "key_mismatch"}
        try:
            Ed25519PublicKey.from_public_bytes(base64.b64decode(pub)).verify(value, data)
        except InvalidSignature:
            return {**out, "reason": "The pack was changed after it was signed.", "code": "tampered"}
        own = own_key(session, tenant_id, create=False)
        trusted = session.execute(text("SELECT 1 FROM pack_trusted_keys WHERE tenant_id = CAST(:t AS uuid) "
                                       "AND key_id = :k AND public_key = :p"), {**_t(tenant_id), "k": kid, "p": pub}).first()
        if (own and own["key_id"] == kid and own["public_key"] == pub) or trusted:
            return {**out, "verified": True, "reason": None}
        return {**out, "reason": f"The signing key {kid} is not trusted by this tenant.", "code": "untrusted_key"}
    except Exception as e:  # noqa: BLE001 - a malformed signature verifies nothing
        return {**out, "reason": f"The signature cannot be read ({type(e).__name__}).", "code": "unreadable"}


# ── the data guard ──────────────────────────────────────────────────────────────────────────────────────────────

def _body_fields(body: Any) -> list[str]:
    if not isinstance(body, dict):
        return []
    out = [body["field"]] if isinstance(body.get("field"), str) else []
    out += [f for f in body.get("fields") or [] if isinstance(f, str)]
    out += [f for f in (body.get("applies_when") or {}) if isinstance(f, str)]
    return list(dict.fromkeys(out))


def _protected(field: str, dictionary) -> str | None:
    """Why the values of ``TABLE.FIELD`` must not leave the tenant, or None."""
    from checks.profiling import is_sensitive

    table, _, name = field.partition(".")
    if not name:
        return None
    f = dictionary.field(table, name)
    if is_sensitive(table, name, getattr(f, "data_element", None)):
        return "the field holds personal data"
    if name.upper() in {k.upper() for k in dictionary.keys(table)}:
        return "the field is a key of its table"
    return None


def _strip_lists(rule_id: str, body: dict, dictionary, stripped: list, excluded: list) -> tuple[dict | None, bool]:
    """``(body without value lists of protected fields, needs_values)``; None when the rule is nothing without its list."""
    out = copy.deepcopy(body)
    needs = False
    for k in _LIST_KEYS:
        if isinstance(out.get(k), list) and isinstance(out.get("field"), str):
            why = _protected(out["field"], dictionary)
            if why:
                if out.get("check_class") in _ONLY_A_LIST:
                    excluded.append({"rule_id": rule_id, "why": f"its only content is a list of values and {why}"})
                    return None, True
                del out[k]
                needs = True
                stripped.append({"rule_id": rule_id, "why": f"{k} removed: {why} ({out['field']})"})
    aw = out.get("applies_when")
    if isinstance(aw, dict):
        for f, v in list(aw.items()):
            if isinstance(v, list) and (why := _protected(f, dictionary)):
                del aw[f]
                needs = True
                stripped.append({"rule_id": rule_id, "why": f"applies_when list on {f} removed: {why}"})
        if not aw:
            out.pop("applies_when", None)
    return out, needs


def _unknown(label: str, got: dict, allowed: set[str], errors: list[str]) -> None:
    extra = sorted(set(got) - allowed)
    if extra:
        errors.append(f"{label} holds keys outside the pack schema: {', '.join(extra)}.")


def guard(doc: dict, dictionary) -> dict:
    """``{stripped, excluded, errors, doc}``: ``doc`` is the document with value lists of sensitive or key fields removed
    (``needs_values`` set) and narrative text dropped; ``errors`` are reasons the file cannot be a pack: a key outside the
    schema, record-like content in a rule body, a field the dictionary does not know. Run before signing and on import."""
    from api.services.rule_authoring import _NARRATIVE

    out = copy.deepcopy(doc)
    stripped: list[dict] = []
    excluded: list[dict] = []
    errors: list[str] = []
    _unknown("The file", out, _TOP, errors)
    _unknown("pack", out.get("pack") or {}, _PACK, errors)
    sections = out.get("sections") or {}
    if not isinstance(sections, dict):
        return {"stripped": [], "excluded": [], "errors": ["The pack has no sections."], "doc": out}
    _unknown("sections", sections, set(SECTIONS), errors)
    if isinstance(out.get("signature"), dict):
        _unknown("signature", out["signature"], _SIG, errors)
    pol = sections.get("policy")
    if isinstance(pol, dict):
        _unknown("policy", pol, _POLICY, errors)
        for g in pol.get("gates") or []:
            _unknown("a policy gate", g if isinstance(g, dict) else {}, _GATE, errors)
    for name, allowed in _ITEM.items():
        items = sections.get(name)
        if items is None:
            continue
        if not isinstance(items, list):
            errors.append(f"{name} must be a list.")
            continue
        keep = []
        for it in items:
            if not isinstance(it, dict):
                errors.append(f"{name} holds an item that is not an object.")
                continue
            _unknown(f"A {name} item", it, allowed, errors)
            rid = str(it.get("rule_id") or it.get("name") or it.get("code") or name)
            body = it.get("body")
            if name == "record_contracts":
                body = None  # a contract term is checked by record_contracts.validate on import
            if isinstance(body, dict):
                for k in list(body):
                    if k in _NARRATIVE:
                        del body[k]
                    elif k in _RECORDLIKE:
                        errors.append(f"{rid}: the rule body carries '{k}', which may hold records.")
                for f in _body_fields(body):
                    if "." in f and dictionary.resolve(f) is None:
                        errors.append(f"{rid}: {f} is not a field of the dictionary.")
                cleaned, needs = _strip_lists(rid, body, dictionary, stripped, excluded)
                if cleaned is None:
                    continue
                it["body"] = cleaned
                if needs:
                    it["needs_values"] = True
            keep.append(it)
        sections[name] = keep
    out["sections"] = sections
    return {"stripped": stripped, "excluded": excluded, "errors": errors, "doc": out}


# ── building the current state ──────────────────────────────────────────────────────────────────────────────────

def _layer_name(kind: str, code: str) -> str:
    return f"{kind}:{code}"


def _entry_view(r: dict) -> dict:
    return {"layer": _layer_name(r["kind"], r["code"]), "rule_id": r["rule_id"], "action": r["action"],
            "severity": r["severity"], "body": r["body"], "note": r["note"]}


def entry_hash(item: dict) -> str:
    c = {k: item.get(k) for k in ("action", "severity", "body")}
    return hashlib.sha256(json.dumps(c, sort_keys=True, separators=(",", ":"), default=str).encode()).hexdigest()[:16]


def catalogue_fingerprint() -> str:
    from checks.lifecycle import rule_hash, shipped_rules

    h = hashlib.sha256()
    for rid, (rule, _p) in sorted(shipped_rules().items()):
        h.update(f"{rid}:{rule_hash(rule)};".encode())
    return h.hexdigest()[:16]


def current(session, tenant_id: str, layers: list[str]) -> dict:
    """The tenant's own sections for ``layers`` (``global``, ``region:CODE``, ``country:CODE``), every section."""
    return _current(session, tenant_id, layers, None)


def _current(session, tenant_id: str, layers: list[str], include: list[str] | None) -> dict:
    """The tenant's own sections of the pack file, for an export and for the import diff. ``layers``: ``global``,
    ``region:CODE``, ``country:CODE``; ``include``: section names (default all but ``policy``, which the route adds)."""
    from checks.lifecycle import load_active_versions, shipped_rule, shipped_rules

    inc = set(include or SECTIONS)
    t = _t(tenant_id)
    out: dict[str, Any] = {}
    want = {x for x in layers if x != "global"}
    if "layers" in inc and want:
        rows = session.execute(text("SELECT kind, code, name, countries FROM rule_layers "
                                                 "WHERE tenant_id = CAST(:t AS uuid) ORDER BY kind, code"), t).mappings().all()
        out["layers"] = [{"kind": r["kind"], "code": r["code"], "name": r["name"], "countries": list(r["countries"] or [])}
                         for r in rows if _layer_name(r["kind"], r["code"]) in want]
    if "entries" in inc and want:
        rows = session.execute(text(
            "SELECT l.kind, l.code, e.rule_id, e.action, e.severity, e.body, e.note FROM rule_layer_entries e "
            "JOIN rule_layers l ON l.id = e.layer_id WHERE e.tenant_id = CAST(:t AS uuid) "
            "ORDER BY l.kind, l.code, e.rule_id"), t).mappings().all()
        out["entries"] = [_entry_view(dict(r)) for r in rows if _layer_name(r["kind"], r["code"]) in want]
    if "global" in layers:
        rules = session.execute(text(
            "SELECT module, split_part(name, ':', 1) AS rid, enabled, severity, source FROM rules "
            "WHERE tenant_id = CAST(:t AS uuid) ORDER BY module, name"), t).mappings().all()
        if "toggles" in inc:
            ship = shipped_rules()
            tog = []
            for r in rules:
                if r["source"] == "promotion":
                    continue
                s = ship.get(r["rid"])
                default_on = s[0].get("enabled", True) if s else True
                sev = r["severity"] if s and r["severity"] != s[0].get("severity") else None
                if bool(r["enabled"]) != bool(default_on) or sev:
                    tog.append({"rule_id": r["rid"], "module": r["module"], "enabled": bool(r["enabled"]), "severity": sev})
            out["toggles"] = tog
        if "promotions" in inc:
            out["promotions"] = [{"rule_id": r["rid"], "module": r["module"]} for r in rules
                                 if r["source"] == "promotion" and r["enabled"]]
        if "authored_rules" in inc:
            out["authored_rules"] = [
                {"rule_id": rid, "module": body.get("module", ""), "body": body, "kind": "learned" if rid.startswith("LR-") else "authored"}
                for rid, body in sorted(load_active_versions(session).items()) if shipped_rule(rid) is None]
        if "record_contracts" in inc:
            rows = session.execute(text("SELECT name, record_contract FROM contracts WHERE tenant_id = CAST(:t AS uuid) "
                                        "AND record_contract IS NOT NULL ORDER BY name"), t).mappings().all()
            out["record_contracts"] = [{"name": r["name"], "module": (r["record_contract"] or {}).get("module", ""),
                                        "record_contract": r["record_contract"]} for r in rows]
    return out


def build(session, tenant_id: str, *, pack_id: str, pack_version: str, name: str, description: str,
          layers: list[str], include: list[str]) -> dict:
    """The unsigned, guarded document. The policy section is added by ``with_policy`` (it needs an async read)."""
    from datetime import datetime, timezone

    from api.services.version import APP_VERSION
    from sap.ddic import get_dictionary

    sections = _current(session, tenant_id, layers, include)
    doc = {"format": FORMAT, "version": VERSION,
           "pack": {"id": pack_id, "version": pack_version, "name": name, "description": description,
                    "created_at": datetime.now(timezone.utc).isoformat(timespec="seconds"), "engine_version": APP_VERSION,
                    "catalogue": catalogue_fingerprint(), "layers": list(layers)},
           "sections": sections}
    g = guard(doc, get_dictionary("s4hana"))
    if g["errors"]:
        raise PackError(g["errors"])
    cleaned = g["doc"]
    cleaned["guard"] = {"stripped": g["stripped"], "excluded": g["excluded"]}
    return cleaned


def with_policy(doc: dict, policy: dict | None) -> dict:
    """The document with the ``policy_packs.export_state`` result as its policy section (before signing)."""
    if policy and (policy.get("applied") or policy.get("gates")):
        doc = {**doc, "sections": {**doc["sections"], "policy": policy}}
    return doc


def counts_of(doc: dict) -> dict[str, int]:
    return {k: len(v) if isinstance(v, list) else (len(v.get("applied", [])) + len(v.get("gates", [])) if isinstance(v, dict) else 0)
            for k, v in (doc.get("sections") or {}).items()}


# ── diff and import ─────────────────────────────────────────────────────────────────────────────────────────────

def diff(session, tenant_id: str, doc: dict) -> dict:
    """``config_bundle.diff`` of the tenant's own state against the pack, section by section; entries that were changed
    locally since an earlier import of a pack are listed under ``conflicts``."""
    layers = list((doc.get("pack") or {}).get("layers") or []) or ["global"]
    have = current(session, tenant_id, list({*layers, *(_layer_name(x["kind"], x["code"]) for x in
                                                         (doc.get("sections") or {}).get("layers") or [])}) + ["global"])
    incoming = {k: v for k, v in (doc.get("sections") or {}).items() if k in SECTIONS and k != "policy"}  # policy: the route
    # a toggle the pack carries without a severity leaves the local severity alone (the import keeps it), so it is not a change
    keep = {(i["module"], i["rule_id"]) for i in incoming.get("toggles") or [] if not i.get("severity")}
    for h in have.get("toggles") or []:
        if (h["module"], h["rule_id"]) in keep:
            h["severity"] = None
    out = config_bundle.diff(have, incoming, SECTIONS)
    out["conflicts"] = _conflicts(session, tenant_id, out)
    return out


def _local_entries(session, tenant_id) -> dict[str, dict]:
    rows = session.execute(text(
        "SELECT l.kind, l.code, e.rule_id, e.action, e.severity, e.body, e.origin_pack, e.origin_version, e.origin_hash "
        "FROM rule_layer_entries e JOIN rule_layers l ON l.id = e.layer_id WHERE e.tenant_id = CAST(:t AS uuid)"),
        {"t": str(tenant_id)}).mappings().all()
    return {f"{_layer_name(r['kind'], r['code'])}:{r['rule_id']}": dict(r) for r in rows}


def _conflicts(session, tenant_id, d: dict) -> list[dict]:
    """Entries the pack would change that differ from what a pack brought (changed locally) or were made locally."""
    items = [i for i in (d["sections"].get("entries") or {}).get("items", []) if i["change"] == "change"]
    if not items:
        return []
    local = _local_entries(session, tenant_id)
    out = []
    for i in items:
        row = local.get(i["key"])
        if row is None:
            continue
        safe = row["origin_hash"] is not None and row["origin_hash"] == entry_hash(row)
        out.append({"section": "entries", "key": i["key"], "changed_locally": not safe,
                    "from_pack": f"{row['origin_pack']} {row['origin_version']}" if row["origin_pack"] else None})
    return out


def _layer_id(session, name: str) -> str | None:
    kind, _, code = name.partition(":")
    return session.execute(text("SELECT id::text FROM rule_layers WHERE kind = :k AND code = :c"),
                           {"k": kind, "c": code}).scalar()


def _rule_for(session, rid: str) -> dict | None:
    from checks.lifecycle import load_active_versions, shipped_rule

    hit = shipped_rule(rid)
    if hit:
        return hit[0]
    body = load_active_versions(session).get(rid)
    return {**body, "id": rid} if body else None


def import_pack(session, tenant_id: str, doc: dict, actor, *, sections: list[str] | None = None) -> dict:
    """``import_with`` keeping local on every conflict."""
    return import_with(session, tenant_id, doc, actor, sections=sections)


def import_with(session, tenant_id: str, doc: dict, actor, *, sections: list[str] | None = None,
                take: list[str] | None = None) -> dict:
    """Verify, then apply the chosen sections (default all) additively. ``take``: keys (``entries:<layer>:<rule>``) of
    conflicting items the importer chooses to overwrite; the default keeps local. The ``policy`` section is returned for
    the route to apply through the async ``policy_packs.import_state``. Raises ``PackError`` (422) or ``PackUntrusted``
    (403)."""
    from api.config import settings
    from api.services import purge, rule_gate
    from sap.ddic import get_dictionary

    g = guard(doc, get_dictionary("s4hana"))
    errors = list(g["errors"])
    if g["stripped"] or g["excluded"]:
        errors.append("The pack holds value lists of sensitive or key fields; it was not made by this export.")
    if errors:
        raise PackError(errors)
    verdict = verify(session, tenant_id, doc)
    if not verdict["verified"] and not settings.pack_allow_unsigned:
        raise PackUntrusted(verdict["reason"] or "The pack is not verified.", verdict)
    pack = doc.get("pack") or {}
    pid, pver = str(pack.get("id") or ""), str(pack.get("version") or "")
    if not pid or not pver:
        raise PackError(["The pack has no id or version."])
    doc = g["doc"]  # narrative text dropped
    d = diff(session, tenant_id, doc)
    pick = [s for s in (sections or list(SECTIONS)) if s in SECTIONS]
    incoming = (doc.get("sections") or {})
    taken = set(take or [])
    conflicts = {c["key"] for c in d["conflicts"]}
    applied: dict[str, dict[str, int]] = {}
    reviews: list[dict] = []
    unknown: list[str] = []
    refused: list[dict] = []
    label = getattr(actor, "email", None) or "system"

    def change_of(section: str, key: str) -> str | None:
        for i in (d["sections"].get(section) or {}).get("items", []):
            if i["key"] == key:
                return i["change"]
        return None

    def count(section: str, what: str) -> None:
        applied.setdefault(section, {"added": 0, "changed": 0, "skipped": 0, "reviews": 0})
        applied[section][what] += 1

    if "layers" in pick:
        for it in incoming.get("layers") or []:
            key = f"{it['kind']}:{it['code']}"
            ch = change_of("layers", key)
            if ch == "same":
                continue
            if it["kind"] == "region":
                clash = session.execute(text(
                    "SELECT code FROM rule_layers WHERE kind = 'region' AND code <> :c AND countries && CAST(:cs AS text[])"),
                    {"c": it["code"], "cs": list(it.get("countries") or [])}).scalar()
                if clash:
                    refused.append({"section": "layers", "key": key, "why": f"A country is already in region {clash}."})
                    count("layers", "skipped")
                    continue
            session.execute(text(
                "INSERT INTO rule_layers (tenant_id, kind, code, name, countries, created_by_label) "
                "VALUES (CAST(:t AS uuid), :k, :c, :n, CAST(:cs AS text[]), :l) "
                "ON CONFLICT (tenant_id, kind, code) DO UPDATE SET name = EXCLUDED.name, countries = EXCLUDED.countries, "
                "updated_at = now()"),
                {"t": str(tenant_id), "k": it["kind"], "c": it["code"], "n": it.get("name") or it["code"],
                 "cs": list(it.get("countries") or []), "l": label})
            count("layers", "added" if ch == "add" else "changed")

    if "toggles" in pick:
        for it in incoming.get("toggles") or []:
            ch = change_of("toggles", f"{it['module']}:{it['rule_id']}")
            if ch == "same":
                continue
            from checks.lifecycle import shipped_rule

            if shipped_rule(it["rule_id"]) is None:
                unknown.append(it["rule_id"])
                count("toggles", "skipped")
                continue
            sev = it.get("severity") if it.get("severity") in SEVERITIES else None
            hit = session.execute(text(
                "UPDATE rules SET enabled = :e, severity = COALESCE(:s, severity), updated_at = now() "
                "WHERE tenant_id = CAST(:t AS uuid) AND module = :m AND split_part(name, ':', 1) = :r RETURNING id"),
                {"t": str(tenant_id), "e": bool(it.get("enabled")), "s": sev, "m": it["module"], "r": it["rule_id"]}).first()
            if not hit:
                rule = _rule_for(session, it["rule_id"]) or {}
                session.execute(text(
                    "INSERT INTO rules (tenant_id, name, description, module, category, severity, enabled, conditions, source) "
                    "VALUES (CAST(:t AS uuid), :n, :d, :m, 'pack', :s, :e, '[]'::jsonb, 'yaml') "
                    "ON CONFLICT (tenant_id, name, module) DO UPDATE SET enabled = EXCLUDED.enabled"),
                    {"t": str(tenant_id), "n": f"{it['rule_id']}: {rule.get('message', it['rule_id'])}"[:255],
                     "d": rule.get("message", ""), "m": it["module"], "s": sev or rule.get("severity", "medium"),
                     "e": bool(it.get("enabled"))})
            count("toggles", "added" if ch == "add" else "changed")

    if "entries" in pick:
        local = _local_entries(session, tenant_id)
        for it in incoming.get("entries") or []:
            key = f"{it['layer']}:{it['rule_id']}"
            ch = change_of("entries", key)
            if ch == "same":
                continue
            lid = _layer_id(session, it["layer"])
            entry_rule = _rule_for(session, it["rule_id"])
            if entry_rule is None:
                unknown.append(it["rule_id"])
                count("entries", "skipped")
                continue
            if lid is None:
                refused.append({"section": "entries", "key": key, "why": "The layer is not defined here."})
                count("entries", "skipped")
                continue
            from checks import layers as L

            if L.rule_org_field(entry_rule, get_dictionary("s4hana")) is None:
                refused.append({"section": "entries", "key": key, "why": "The rule's table has none of the six layer fields (company code, plant, country, valuation area, sales organisation, purchasing organisation)."})
                count("entries", "skipped")
                continue
            if key in conflicts and f"entries:{key}" not in taken:
                count("entries", "skipped")
                continue
            if it["action"] == "body":  # a regional rewrite of a rule is a new rule for that region: gated
                rv = rule_gate.open_review(session, str(tenant_id), rule_gate.Candidate(
                    "lifecycle", f"{lid}:{it['rule_id']}", entry_rule.get("module", ""), it["rule_id"],
                    {**entry_rule, **(it.get("body") or {})}), actor)
                reviews.append({"key": key, "review": (rv or {}).get("id") if isinstance(rv, dict) else rv})
                count("entries", "reviews")
                continue
            h = entry_hash(it)
            session.execute(text(
                "INSERT INTO rule_layer_entries (tenant_id, layer_id, rule_id, action, severity, body, note, origin_pack, "
                "origin_version, origin_hash, updated_by_label) VALUES (CAST(:t AS uuid), CAST(:l AS uuid), :r, :a, :s, "
                "CAST(:b AS jsonb), :n, :op, :ov, :oh, :u) ON CONFLICT (tenant_id, layer_id, rule_id) DO UPDATE SET "
                "action = EXCLUDED.action, severity = EXCLUDED.severity, body = EXCLUDED.body, note = EXCLUDED.note, "
                "origin_pack = EXCLUDED.origin_pack, origin_version = EXCLUDED.origin_version, "
                "origin_hash = EXCLUDED.origin_hash, updated_by_label = EXCLUDED.updated_by_label, updated_at = now()"),
                {"t": str(tenant_id), "l": lid, "r": it["rule_id"], "a": it["action"],
                 "s": it.get("severity") if it["action"] == "severity" else None,
                 "b": json.dumps(it.get("body")) if it.get("body") is not None else None, "n": it.get("note"),
                 "op": pid, "ov": pver, "oh": h, "u": label})
            count("entries", "added" if key not in local else "changed")

    if "promotions" in pick:
        for it in incoming.get("promotions") or []:
            if change_of("promotions", f"{it['module']}:{it['rule_id']}") == "same":
                continue
            promoted = _rule_for(session, it["rule_id"])
            if promoted is None:
                unknown.append(it["rule_id"])
                count("promotions", "skipped")
                continue
            rv = rule_gate.open_review(session, str(tenant_id), rule_gate.Candidate(
                "pack", f"promotion:{it['rule_id']}", it["module"], it["rule_id"], promoted), actor)
            reviews.append({"key": f"promotions:{it['rule_id']}", "review": (rv or {}).get("id") if isinstance(rv, dict) else rv})
            count("promotions", "reviews")

    if "authored_rules" in pick:
        for it in incoming.get("authored_rules") or []:
            if change_of("authored_rules", str(it["rule_id"])) == "same":
                continue
            body = it.get("body") or {}
            if it.get("needs_values"):  # cannot be sampled until its list is filled: a draft, no review yet
                new_id = "PK-" + hashlib.sha256(f"{pid}:{it['rule_id']}".encode()).hexdigest()[:8]
                session.execute(text(
                    "INSERT INTO rule_versions (tenant_id, rule_id, version, body, state, note, created_by) "
                    "SELECT CAST(:t AS uuid), :r, 1, CAST(:b AS jsonb), 'draft', :n, :u WHERE NOT EXISTS "
                    "(SELECT 1 FROM rule_versions WHERE tenant_id = CAST(:t AS uuid) AND rule_id = :r)"),
                    {"t": str(tenant_id), "r": new_id, "b": json.dumps({**body, "id": new_id}), "u": label,
                     "n": f"From pack {pid} {pver} ({it['rule_id']}): the list of values is to be filled"})
                count("authored_rules", "added")
                continue
            rv = rule_gate.open_review(session, str(tenant_id), rule_gate.Candidate(
                "pack", str(it["rule_id"]), it.get("module") or body.get("module", ""), None, body), actor)
            reviews.append({"key": f"authored_rules:{it['rule_id']}", "review": (rv or {}).get("id") if isinstance(rv, dict) else rv})
            count("authored_rules", "reviews")

    if "record_contracts" in pick:
        from api.services import record_contracts

        for it in incoming.get("record_contracts") or []:
            ch = change_of("record_contracts", str(it["name"]))
            if ch == "same":
                continue
            errs = record_contracts.validate_for(session, it["record_contract"], get_dictionary("s4hana"))
            if errs:
                refused.append({"section": "record_contracts", "key": it["name"], "why": errs[0]})
                count("record_contracts", "skipped")
                continue
            if ch == "change":
                hit = session.execute(text(
                    "UPDATE contracts SET record_contract = CAST(:r AS jsonb) WHERE tenant_id = CAST(:t AS uuid) "
                    "AND name = :n AND status = 'draft' RETURNING id"),
                    {"t": str(tenant_id), "n": it["name"], "r": json.dumps(it["record_contract"])}).first()
                count("record_contracts", "changed" if hit else "skipped")
                continue
            session.execute(text(
                "INSERT INTO contracts (id, tenant_id, name, producer, consumer, status, record_contract) VALUES "
                "(CAST(:i AS uuid), CAST(:t AS uuid), :n, :p, 'Meridian', 'draft', CAST(:r AS jsonb))"),
                {"i": str(uuid.uuid4()), "t": str(tenant_id), "n": it["name"], "p": pid,
                 "r": json.dumps(it["record_contract"])})
            count("record_contracts", "added")

    policy = incoming.get("policy") if "policy" in pick else None
    totals = {"add": d["totals"]["add"], "change": d["totals"]["change"], "same": d["totals"]["same"], "kept": d["totals"]["kept"]}
    sha = sha256_of(doc)
    result = {"applied": applied, "reviews": reviews, "unknown_rules": sorted(set(unknown)), "refused": refused,
              "conflicts": d["conflicts"], "verified": verdict["verified"], "signer": verdict["signer"],
              "key_id": verdict["key_id"], "sha256": sha, "policy": policy, "diff": totals}
    session.execute(text(
        "INSERT INTO rule_pack_imports (tenant_id, pack_id, pack_version, name, sha256, signer, key_id, verified, diff, "
        "applied, imported_by_label) VALUES (CAST(:t AS uuid), :p, :v, :n, :s, :sg, :k, :ok, CAST(:d AS jsonb), "
        "CAST(:a AS jsonb), :l) ON CONFLICT (tenant_id, pack_id, pack_version, sha256) DO UPDATE SET "
        "applied = EXCLUDED.applied, diff = EXCLUDED.diff, imported_by_label = EXCLUDED.imported_by_label"),
        {"t": str(tenant_id), "p": pid, "v": pver, "n": pack.get("name"), "s": sha, "sg": verdict["signer"],
         "k": verdict["key_id"], "ok": bool(verdict["verified"]), "d": json.dumps(totals),
         "a": json.dumps({"sections": applied, "reviews": [r["review"] for r in reviews]}, default=str), "l": label})
    purge.write_audit_row(session, tenant_id, actor, "rule_pack.import", "rule_pack", f"{pid}:{pver}",
                          {"sha256": sha, "signer": verdict["signer"], "key_id": verdict["key_id"],
                           "verified": bool(verdict["verified"]), "unverified_allowed": not verdict["verified"],
                           "totals": totals, "sections": pick})
    return result


# ── layers and entries (what the screens read and write) ────────────────────────────────────────────────────────

def layers_list(session, tenant_id: str) -> list[dict]:
    rows = session.execute(text(
        "SELECT l.id::text AS id, l.kind, l.code, l.name, l.countries, l.created_by_label, l.updated_at, "
        "(SELECT count(*) FROM rule_layer_entries e WHERE e.layer_id = l.id) AS entries FROM rule_layers l "
        "ORDER BY l.kind, l.code")).mappings().all()
    return [dict(r) for r in rows]


def layer_save(session, tenant_id: str, actor, *, layer_id: str | None, kind: str, code: str, name: str,
               countries: list[str]) -> dict:
    """Create or update a layer. A country may sit in at most one region; a country layer has no country list."""
    code = code.strip().upper()
    countries = sorted({c.strip().upper() for c in countries if c.strip()}) if kind == "region" else []
    if kind == "region":
        if not countries:
            raise PackError(["A region needs at least one country."])
        clash = session.execute(text(
            "SELECT code FROM rule_layers WHERE kind = 'region' AND code <> :c AND countries && CAST(:cs AS text[])"),
            {"c": code, "cs": countries}).scalar()
        if clash:
            raise PackError([f"A country is already in region {clash}."])
    label = getattr(actor, "email", None) or "system"
    if layer_id:
        row = session.execute(text(
            "UPDATE rule_layers SET name = :n, countries = CAST(:cs AS text[]), updated_at = now() WHERE id = CAST(:i AS uuid) "
            "RETURNING id::text AS id, kind, code, name, countries"), {"i": layer_id, "n": name, "cs": countries}).mappings().first()
    else:
        row = session.execute(text(
            "INSERT INTO rule_layers (tenant_id, kind, code, name, countries, created_by_label) VALUES "
            "(CAST(:t AS uuid), :k, :c, :n, CAST(:cs AS text[]), :l) RETURNING id::text AS id, kind, code, name, countries"),
            {"t": str(tenant_id), "k": kind, "c": code, "n": name, "cs": countries, "l": label}).mappings().first()
    return dict(row) if row else {}


def layer_delete(session, tenant_id: str, layer_id: str) -> bool:
    return session.execute(text("DELETE FROM rule_layers WHERE id = CAST(:i AS uuid) RETURNING id"), {"i": layer_id}).first() is not None


def entry_save(session, tenant_id: str, actor, *, rule_id: str, layer_id: str, action: str, severity: str | None,
               body: dict | None, note: str | None) -> dict:
    """Save one layer entry. Refused (``PackError``) when the rule's table has no organisational field. A ``body`` entry
    goes through the precision gate: the returned dict has ``review`` when a sample review is required first."""
    from api.services import rule_gate
    from checks import layers as L
    from sap.ddic import get_dictionary

    rule = _rule_for(session, rule_id)
    if rule is None:
        raise PackError([f"Rule {rule_id} is not known."])
    field = L.rule_org_field(rule, get_dictionary("s4hana"))
    if field is None:
        raise PackError(["This rule's table has none of the six layer fields (company code, plant, country, valuation area, sales organisation, purchasing organisation), so it can only be set globally."])
    if action == "severity" and severity not in SEVERITIES:
        raise PackError(["A severity entry needs a severity."])
    if action == "body":
        if not isinstance(body, dict) or not body:
            raise PackError(["A body entry needs the changed parts of the rule."])
        errs = [f"{f} is not a field of the dictionary." for f in _body_fields(body)
                if "." in f and get_dictionary("s4hana").resolve(f) is None]
        if errs:
            raise PackError(errs)
        review = rule_gate.require(session, str(tenant_id), rule_gate.Candidate(
            "lifecycle", f"{layer_id}:{rule_id}", rule.get("module", ""), rule_id, {**rule, **body}))
        if review:
            return {"review": review}
    label = getattr(actor, "email", None) or "system"
    uid = getattr(actor, "user_id", None)
    row = session.execute(text(
        "INSERT INTO rule_layer_entries (tenant_id, layer_id, rule_id, action, severity, body, note, updated_by, "
        "updated_by_label) VALUES (CAST(:t AS uuid), CAST(:l AS uuid), :r, :a, :s, CAST(:b AS jsonb), :n, CAST(:u AS uuid), :lb) "
        "ON CONFLICT (tenant_id, layer_id, rule_id) DO UPDATE SET action = EXCLUDED.action, severity = EXCLUDED.severity, "
        "body = EXCLUDED.body, note = EXCLUDED.note, updated_by = EXCLUDED.updated_by, "
        "updated_by_label = EXCLUDED.updated_by_label, updated_at = now() RETURNING id::text AS id"),
        {"t": str(tenant_id), "l": layer_id, "r": rule_id, "a": action, "s": severity if action == "severity" else None,
         "b": json.dumps(body) if action == "body" else None, "n": note, "u": uid, "lb": label}).mappings().first()
    return {"id": row["id"], "field": field}


def entry_delete(session, tenant_id: str, rule_id: str, layer_id: str) -> bool:
    return session.execute(text("DELETE FROM rule_layer_entries WHERE layer_id = CAST(:l AS uuid) AND rule_id = :r RETURNING id"),
                           {"l": layer_id, "r": rule_id}).first() is not None


def overrides(session, tenant_id: str, *, rule_id: str | None = None) -> list[dict]:
    """Every layer entry with where it came from; ``differs_from`` names the pack when it was changed locally since."""
    rows = session.execute(text(
        "SELECT l.kind, l.code, e.rule_id, e.action, e.severity, e.body, e.note, e.origin_pack, e.origin_version, "
        "e.origin_hash, e.updated_by_label, e.updated_at FROM rule_layer_entries e JOIN rule_layers l ON l.id = e.layer_id "
        "WHERE e.tenant_id = CAST(:t AS uuid) AND (CAST(:r AS text) IS NULL OR e.rule_id = :r) "
        "ORDER BY e.rule_id, l.kind, l.code"), {"r": rule_id, "t": str(tenant_id)}).mappings().all()
    out = []
    for r in rows:
        r = dict(r)
        local = bool(r["origin_hash"]) and r["origin_hash"] != entry_hash(r)
        out.append({"layer": _layer_name(r["kind"], r["code"]), "rule_id": r["rule_id"], "action": r["action"],
                    "severity": r["severity"], "body": r["body"], "note": r["note"],
                    "origin_pack": r["origin_pack"], "origin_version": r["origin_version"],
                    "changed_locally": local,
                    "differs_from": f"pack {r['origin_pack']} {r['origin_version']}" if local and r["origin_pack"] else None,
                    "updated_by": r["updated_by_label"], "updated_at": r["updated_at"]})
    return out


def rule_layers(session, tenant_id: str, rule_id: str) -> dict:
    """One rule's global, region and country values side by side."""
    from checks import layers as L
    from checks.lifecycle import load_active_versions
    from sap.ddic import get_dictionary

    rule = _rule_for(session, rule_id)
    row = session.execute(text(
        "SELECT enabled, severity FROM rules WHERE tenant_id = CAST(:t AS uuid) AND split_part(name, ':', 1) = :r LIMIT 1"),
        {**_t(tenant_id), "r": rule_id}).mappings().first()
    entries = {o["layer"]: o for o in overrides(session, tenant_id, rule_id=rule_id)}
    layers = layers_list(session, tenant_id)
    field = L.rule_org_field(rule, get_dictionary("s4hana")) if rule else None
    shown = []
    for l in layers:
        key = _layer_name(l["kind"], l["code"])
        shown.append({"layer": key, "kind": l["kind"], "code": l["code"], "name": l["name"], "countries": l["countries"],
                      "layer_id": l["id"], "entry": entries.get(key)})
    return {"rule_id": rule_id, "org_field": field, "can_layer": field is not None,
            "global": {"enabled": bool(row["enabled"]) if row else (rule or {}).get("enabled", True),
                       "severity": (row["severity"] if row and row["severity"] else (rule or {}).get("severity")),
                       "has_tenant_body": rule_id in load_active_versions(session)},
            "regions": [s for s in shown if s["kind"] == "region"], "countries": [s for s in shown if s["kind"] == "country"]}


# ── keys ────────────────────────────────────────────────────────────────────────────────────────────────────────

def keys_list(session, tenant_id: str) -> dict:
    own = own_key(session, tenant_id, create=False)
    trusted = session.execute(text("SELECT id::text AS id, key_id, public_key, label, added_by_label, created_at "
                                   "FROM pack_trusted_keys ORDER BY created_at")).mappings().all()
    return {"own": own, "trusted": [dict(r) for r in trusted]}


def key_trust(session, tenant_id: str, actor, *, public_key: str, key_id: str, label: str) -> dict:
    """Trust a signer. The administrator confirms the key id the exporter read out; a mismatch is refused."""
    try:
        got = key_id_of(public_key)
    except Exception as e:  # noqa: BLE001
        raise PackError(["The public key is not base64 of an Ed25519 key."]) from e
    if len(base64.b64decode(public_key)) != 32:
        raise PackError(["The public key is not an Ed25519 key."])
    if got != key_id:
        raise PackError([f"The key id does not match the public key (it is {got})."])
    row = session.execute(text(
        "INSERT INTO pack_trusted_keys (tenant_id, key_id, public_key, label, added_by_label) VALUES "
        "(CAST(:t AS uuid), :k, :p, :l, :a) ON CONFLICT (tenant_id, key_id) DO UPDATE SET label = EXCLUDED.label "
        "RETURNING id::text AS id"), {**_t(tenant_id), "k": key_id, "p": public_key, "l": label,
                                      "a": getattr(actor, "email", None) or "system"}).mappings().first()
    return {"id": row["id"], "key_id": key_id, "label": label}


def key_untrust(session, tenant_id: str, key_id: str) -> bool:
    return session.execute(text("DELETE FROM pack_trusted_keys WHERE key_id = :k RETURNING id"), {"k": key_id}).first() is not None
