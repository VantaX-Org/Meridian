"""Rule pack file, signature and data guard (docs/phase2/W5-scale-aletheia-spec.md section 8.4). No database: a fake session
answers the key lookups."""
from __future__ import annotations

import base64
import copy
import hashlib
import json

import pytest
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

from api.services import config_bundle, rule_pack
from sap.ddic import get_dictionary

D = get_dictionary("s4hana")


class _R:
    def __init__(self, row):
        self.row = row

    def mappings(self):
        return self

    def first(self):
        return self.row


class Session:
    """Answers pack_trusted_keys (a params key ``k`` in ``trusted``) and pack_signing_keys (``own``)."""

    def __init__(self, trusted=(), own=None):
        self.trusted, self.own = set(trusted), own

    def execute(self, stmt, params=None):
        sql = str(stmt)
        if "pack_trusted_keys" in sql:
            return _R((1,) if (params or {}).get("k") in self.trusted else None)
        if "pack_signing_keys" in sql:
            return _R(self.own)
        raise AssertionError(sql)


def keypair():
    sk = Ed25519PrivateKey.generate()
    pub = base64.b64encode(sk.public_key().public_bytes(serialization.Encoding.Raw, serialization.PublicFormat.Raw)).decode()
    return sk, pub, rule_pack.key_id_of(pub)


def signed(doc, sk, pub, kid, signer="tenant"):
    data = rule_pack.canonical(doc)
    return {**doc, "signature": {"alg": "Ed25519", "signer": signer, "key_id": kid, "public_key": pub,
                                 "signed_sha256": hashlib.sha256(data).hexdigest(),
                                 "value": base64.b64encode(sk.sign(data)).decode()}}


DOC = {"format": rule_pack.FORMAT, "version": 1,
       "pack": {"id": "acme", "version": "3", "name": "Acme", "layers": ["global"]},
       "sections": {"toggles": [{"rule_id": "MM013", "module": "material_master", "enabled": False, "severity": None}]},
       "guard": {"stripped": [], "excluded": []}}


def test_canonical_form_ignores_key_order_and_the_signature():
    a = {"b": 1, "a": {"y": [1, 2], "x": "é"}, "signature": {"value": "zz"}}
    b = {"a": {"x": "é", "y": [1, 2]}, "b": 1}
    assert rule_pack.canonical(a) == rule_pack.canonical(b) == '{"a":{"x":"é","y":[1,2]},"b":1}'.encode("utf-8")


def test_signature_round_trip_and_trust():
    sk, pub, kid = keypair()
    doc = signed(DOC, sk, pub, kid)
    ok = rule_pack.verify(Session(trusted={kid}), "t", doc)
    assert (ok["verified"], ok["signer"], ok["key_id"], ok["reason"]) == (True, "tenant", kid, None)
    # the exporting tenant trusts its own key without an entry in pack_trusted_keys
    assert rule_pack.verify(Session(own={"key_id": kid, "public_key": pub}), "t", doc)["verified"] is True


def test_untrusted_key_is_refused_and_named():
    sk, pub, kid = keypair()
    v = rule_pack.verify(Session(), "t", signed(DOC, sk, pub, kid))
    assert v["verified"] is False and kid in v["reason"] and "not trusted" in v["reason"] and v["code"] == "untrusted_key"


def test_tampered_pack_is_refused():
    sk, pub, kid = keypair()
    doc = signed(DOC, sk, pub, kid)
    bad = copy.deepcopy(doc)
    bad["sections"]["toggles"][0]["enabled"] = True
    v = rule_pack.verify(Session(trusted={kid}), "t", bad)
    assert v["verified"] is False and "changed after it was signed" in v["reason"] and v["code"] == "tampered"
    # even with the digest recomputed by the attacker, the signature no longer holds
    bad["signature"]["signed_sha256"] = hashlib.sha256(rule_pack.canonical(bad)).hexdigest()
    v2 = rule_pack.verify(Session(trusted={kid}), "t", bad)
    assert v2["verified"] is False and v2["code"] == "tampered"
    # a swapped public key whose id was kept is refused
    other = keypair()
    forged = signed(DOC, other[0], other[1], kid)
    assert "does not match" in rule_pack.verify(Session(trusted={kid}), "t", forged)["reason"]


def test_unsigned_and_vendor(monkeypatch):
    assert rule_pack.verify(Session(), "t", DOC) == {"signer": "none", "key_id": None, "verified": False,
                                                     "reason": "The pack is not signed.", "code": "unsigned"}
    from api.middleware import licence_keys

    sk, pub, kid = keypair()
    doc = signed(DOC, sk, pub, kid, signer="vendor")
    monkeypatch.setattr(licence_keys, "verify", lambda sig, msg: msg == rule_pack.canonical(doc))
    assert rule_pack.verify(Session(), "t", doc)["verified"] is True  # no tenant trust needed for the vendor
    monkeypatch.setattr(licence_keys, "verify", lambda sig, msg: False)
    assert rule_pack.verify(Session(), "t", doc)["verified"] is False


def _body(**kw):
    return {"id": "X1", "module": "vendor_master", "check_class": "custom_check", "severity": "high", **kw}


def _doc(*authored):
    return {**DOC, "sections": {"authored_rules": [{"rule_id": f"LR-{i}", "module": "vendor_master", "body": b, "kind": "learned"}
                                                   for i, b in enumerate(authored)]}}


def test_guard_strips_value_lists_of_key_and_sensitive_fields():
    key_field = "LFA1.LIFNR"
    assert D.resolve(key_field) and "LIFNR" in D.keys("LFA1")
    ok_field = "LFA1.KTOKK"
    assert rule_pack._protected(ok_field, D) is None
    g = rule_pack.guard(_doc(_body(field=key_field, allowed=["V1", "V2"], applies_when={"LFA1.LAND1": ["ZA"]}),
                             _body(field=ok_field, allowed=["KRED", "LIEF"])), D)
    first, second = g["doc"]["sections"]["authored_rules"]
    assert "allowed" not in first["body"] and first["needs_values"] is True
    assert first["body"]["applies_when"] == {"LFA1.LAND1": ["ZA"]}  # LAND1 is neither a key nor personal data
    assert second["body"]["allowed"] == ["KRED", "LIEF"] and "needs_values" not in second
    assert [s["rule_id"] for s in g["stripped"]] == ["LR-0"] and not g["errors"]


def test_guard_excludes_a_rule_that_is_only_a_list():
    g = rule_pack.guard(_doc(_body(check_class="domain_value_check", field="LFA1.LIFNR", allowed_values=["V1"])), D)
    assert g["doc"]["sections"]["authored_rules"] == []
    assert g["excluded"][0]["rule_id"] == "LR-0" and "list of values" in g["excluded"][0]["why"]


def test_guard_drops_narrative_and_refuses_what_is_not_schema():
    g = rule_pack.guard(_doc(_body(field="LFA1.KTOKK", why_it_matters="Because ACME 4711 says so", sap_impact="x")), D)
    assert set(g["doc"]["sections"]["authored_rules"][0]["body"]) == {"id", "module", "check_class", "severity", "field"}
    bad = copy.deepcopy(DOC)
    bad["extra"] = 1
    bad["sections"]["toggles"][0]["samples"] = ["LIFNR=1"]
    bad["sections"]["mystery"] = []
    errs = " ".join(rule_pack.guard(bad, D)["errors"])
    assert "extra" in errs and "samples" in errs and "mystery" in errs
    rec = rule_pack.guard(_doc(_body(field="LFA1.KTOKK", examples=[{"LIFNR": "1"}])), D)
    assert any("examples" in e for e in rec["errors"])
    nofield = rule_pack.guard(_doc(_body(field="LFA1.NOPE")), D)
    assert any("LFA1.NOPE" in e and "dictionary" in e for e in nofield["errors"])


def test_import_rejects_a_bad_file_before_touching_the_database():
    bad = copy.deepcopy(DOC)
    bad["sections"]["toggles"][0]["rule_text"] = "x"
    with pytest.raises(rule_pack.PackError) as e:  # the route answers 422 {detail, errors}
        rule_pack.import_pack(None, "t", bad, None)
    assert "rule_text" in e.value.errors[0]
    from api.routes.rule_packs import _422

    assert _422(e.value).status_code == 422 and _422(e.value).detail["errors"] == e.value.errors
    stripped = _doc(_body(field="LFA1.LIFNR", allowed=["V1"]))
    with pytest.raises(rule_pack.PackError) as e2:
        rule_pack.import_pack(None, "t", stripped, None)
    assert "value lists" in e2.value.errors[0]


def test_unverified_pack_cannot_apply_unless_the_flag_allows(monkeypatch):
    from api.config import settings

    monkeypatch.setattr(settings, "pack_allow_unsigned", False)
    with pytest.raises(rule_pack.PackUntrusted) as e:
        rule_pack.import_pack(Session(), "t", DOC, None)
    assert e.value.verdict["signer"] == "none" and "not signed" in str(e.value)
    sk, pub, kid = keypair()
    with pytest.raises(rule_pack.PackUntrusted) as e:
        rule_pack.import_pack(Session(), "t", signed(DOC, sk, pub, kid), None)
    assert kid in str(e.value)


def test_built_pack_carries_no_records_keys_or_evidence(monkeypatch):
    sections = {"toggles": DOC["sections"]["toggles"],
                "authored_rules": [{"rule_id": "LR-1", "module": "vendor_master", "kind": "learned",
                                    "body": _body(field="LFA1.KTOKK", allowed=["KRED"], why_it_matters="narrative")}]}
    monkeypatch.setattr(rule_pack, "_current", lambda *a, **k: copy.deepcopy(sections))
    monkeypatch.setattr(rule_pack, "catalogue_fingerprint", lambda: "abc")
    doc = rule_pack.build(None, "t", pack_id="acme", pack_version="1", name="Acme", description="", layers=["global"],
                          include=list(rule_pack.SECTIONS))
    assert set(doc) == {"format", "version", "pack", "sections", "guard"}
    assert set(doc["pack"]) <= rule_pack._PACK and "tenant" not in json.dumps(doc["pack"])
    assert "narrative" not in json.dumps(doc) and doc["guard"] == {"stripped": [], "excluded": []}
    assert rule_pack.counts_of(doc) == {"toggles": 1, "authored_rules": 1}


def test_trusting_a_key_needs_its_id():
    _, pub, kid = keypair()
    with pytest.raises(rule_pack.PackError, match="does not match"):
        rule_pack.key_trust(None, "t", None, public_key=pub, key_id="0" * 16, label="x")
    with pytest.raises(rule_pack.PackError):
        rule_pack.key_trust(None, "t", None, public_key="!!", key_id=kid, label="x")


def test_pack_sections_diff_and_the_tenant_bundle_is_unchanged():
    assert config_bundle.SECTIONS == ("settings", "rules", "mappings", "waves", "sla_policies", "escalation")
    assert config_bundle.validate({"format": config_bundle.FORMAT, "version": 1, "sections": {"layers": []}})  # still unknown there
    have = {"layers": [{"kind": "region", "code": "EMEA", "name": "EMEA", "countries": ["ZA"]}],
            "entries": [{"layer": "country:ZA", "rule_id": "FI021", "action": "severity", "severity": "low", "body": None, "note": None}],
            "toggles": [{"rule_id": "MM013", "module": "mm", "enabled": True, "severity": None}]}
    new = {"layers": [{"kind": "region", "code": "EMEA", "name": "EMEA", "countries": ["ZA", "DE"]},
                      {"kind": "country", "code": "ZA", "name": "ZA", "countries": []}],
           "entries": [{"layer": "country:ZA", "rule_id": "FI021", "action": "severity", "severity": "high", "body": None, "note": None}],
           "toggles": [{"rule_id": "MM013", "module": "mm", "enabled": True, "severity": None}],
           "policy": {"applied": ["gdpr"], "gates": []}}
    d = config_bundle.diff(have, new, config_bundle.PACK_SECTIONS)
    s = d["sections"]
    assert (s["layers"]["add"], s["layers"]["change"]) == (1, 1) and s["entries"]["change"] == 1 and s["toggles"]["same"] == 1
    assert s["entries"]["items"][0]["key"] == "country:ZA:FI021" and s["policy"]["add"] == 1
    assert s["layers"]["kept"] == 0 and d["totals"]["add"] == 2
