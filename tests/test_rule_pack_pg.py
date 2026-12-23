"""Rule packs against real Postgres (docs/phase2/W5-scale-aletheia-spec.md section 14, lane C).

Real: pack keys (the private half encrypted), trusted keys, layers and entries, toggles, contracts, imports, audit rows.
Faked: the precision gate (lane A fills rule_gate; open_review is recorded) and the licence verification of a vendor key."""
from __future__ import annotations

import json
import os
import uuid

import httpx
import pytest
from cryptography.fernet import Fernet
from sqlalchemy import text

from tests import test_replay_support as sup

pytestmark = pytest.mark.skipif(not os.getenv("MERIDIAN_TEST_DB_URL"), reason="requires MERIDIAN_TEST_DB_URL")


@pytest.fixture(autouse=True)
def kek(monkeypatch):
    from api.utils import crypto

    monkeypatch.setenv("LLM_KEK", Fernet.generate_key().decode())
    monkeypatch.setattr(crypto, "_encryptor", None)


@pytest.fixture
def eng():
    return sup.owner_engine()


@pytest.fixture
def a(eng):
    return sup.tenant(eng)


@pytest.fixture
def b(eng):
    return sup.tenant(eng)


@pytest.fixture
def gate(monkeypatch):
    from api.services import rule_gate

    opened = []

    def open_review(session, tenant_id, cand, actor=None, intent_id=None):
        opened.append(cand)
        return {"id": str(uuid.uuid4()), "status": "sampling", "source": cand.source, "source_ref": cand.source_ref}

    monkeypatch.setattr(rule_gate, "open_review", open_review)
    monkeypatch.setattr(rule_gate, "require", lambda *a, **k: None)
    return opened


def shipped():
    from checks.lifecycle import shipped_rules

    rid, (rule, _p) = next((k, v) for k, v in shipped_rules().items() if v[0].get("module") and v[0].get("enabled", True))
    return rid, rule


def seed_rule(eng, tid, rid, rule, enabled=True):
    with eng.begin() as c:
        sup.as_tenant(c, tid)
        c.execute(text("INSERT INTO rules (tenant_id, name, description, module, category, severity, enabled, conditions, source) "
                       "VALUES (:t, :n, '', :m, 'x', :s, :e, '[]'::jsonb, 'yaml') ON CONFLICT DO NOTHING"),
                  {"t": tid, "n": f"{rid}: m", "m": rule["module"], "s": rule.get("severity", "medium"), "e": enabled})


def export(eng, tid, **kw):
    from api.services import rule_pack

    with sup.session(eng, tid) as s:
        doc = rule_pack.build(s, tid, pack_id="acme", pack_version="3", name="Acme", description="",
                              layers=kw.get("layers", ["global"]), include=kw.get("include", list(rule_pack.SECTIONS)))
        out = rule_pack.sign(s, tid, doc)
        s.commit()
    return out


def trust(eng, tid, signed):
    from api.services import rule_pack

    sig = signed["signature"]
    with sup.session(eng, tid) as s:
        rule_pack.key_trust(s, tid, None, public_key=sig["public_key"], key_id=sig["key_id"], label="Acme")
        s.commit()


def run_import(eng, tid, doc, **kw):
    from api.services import rule_pack
    from api.services.purge import Actor

    with sup.session(eng, tid) as s:
        out = rule_pack.import_pack(s, tid, doc, Actor(email="admin@example.test"), **kw)
        s.commit()
    return out


def rows(eng, tid, sql, **p):
    with eng.begin() as c:
        sup.as_tenant(c, tid)
        # the test role is a superuser and bypasses RLS: the tenant is filtered by hand ("tenant_id = :_t")
        return c.execute(text(sql), {**p, "_t": tid}).mappings().all()


def test_untrusted_pack_dry_runs_but_does_not_apply_until_trusted(eng, a, b, gate):
    from api.services import rule_pack

    rid, rule = shipped()
    seed_rule(eng, a, rid, rule, enabled=False)
    signed = export(eng, a)
    with sup.session(eng, b) as s:
        v = rule_pack.verify(s, b, signed)
        d = rule_pack.diff(s, b, signed)
    assert v["verified"] is False and v["key_id"] in v["reason"] and d["totals"]["add"] >= 1  # the dry run still shows the diff
    with pytest.raises(rule_pack.PackUntrusted):
        run_import(eng, b, signed)
    assert rows(eng, b, "SELECT 1 FROM rule_pack_imports WHERE tenant_id = :_t") == []
    trust(eng, b, signed)
    out = run_import(eng, b, signed)
    assert out["verified"] is True and out["signer"] == "tenant"


def test_unsigned_apply_is_403_over_http_and_dry_run_is_not(eng, a, gate, monkeypatch):
    from api.routes import rule_packs

    uid = sup.user(eng, a, "admin1")
    rid, rule = shipped()
    doc = export(eng, a)
    unsigned = {k: v for k, v in doc.items() if k != "signature"}
    app, aeng = sup.route_app(eng, a, [rule_packs.router], {uid: "admin1"})

    async def call():
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://t") as c:
            h = sup.headers(uid)
            dry = await c.post("/api/v1/rule-packs/import?dry_run=true", json={"pack": unsigned}, headers=h)
            real = await c.post("/api/v1/rule-packs/import?dry_run=false", json={"pack": unsigned}, headers=h)
            bad = await c.post("/api/v1/rule-packs/import?dry_run=true", json={"pack": {**unsigned, "extra": 1}}, headers=h)
            return dry, real, bad

    dry, real, bad = sup.go(call(), aeng)
    assert dry.status_code == 200 and dry.json()["can_apply"] is False and dry.json()["signer"] == "none"
    assert real.status_code == 403 and "not signed" in real.json()["detail"]["detail"]
    assert bad.status_code == 422 and "extra" in bad.json()["detail"]["errors"][0]


def test_flag_allows_unverified_apply_and_audits_it(eng, a, gate, monkeypatch):
    from api.config import settings

    rid, rule = shipped()
    seed_rule(eng, a, rid, rule, enabled=False)
    doc = {k: v for k, v in export(eng, a).items() if k != "signature"}
    monkeypatch.setattr(settings, "pack_allow_unsigned", True)
    out = run_import(eng, a, doc)
    assert out["verified"] is False
    (au,) = rows(eng, a, "SELECT after_json FROM audit_log WHERE action = 'rule_pack.import' AND tenant_id = :_t")
    assert au["after_json"]["verified"] is False and au["after_json"]["unverified_allowed"] is True


def test_vendor_signed_pack_verifies_without_a_trusted_key(eng, a, b, gate, monkeypatch):
    from api.middleware import licence_keys
    from api.services import rule_pack

    signed = export(eng, a)
    signed["signature"] = {**signed["signature"], "signer": "vendor"}
    monkeypatch.setattr(licence_keys, "verify", lambda sig, msg: True)
    with sup.session(eng, b) as s:
        assert rule_pack.verify(s, b, signed)["verified"] is True
    monkeypatch.setattr(licence_keys, "verify", lambda sig, msg: False)
    with sup.session(eng, b) as s:
        assert rule_pack.verify(s, b, signed)["verified"] is False


def test_import_is_additive_and_applies_toggles_at_once(eng, a, b, gate):
    rid, rule = shipped()
    seed_rule(eng, a, rid, rule, enabled=False)
    seed_rule(eng, b, rid, rule, enabled=True)
    with eng.begin() as c:
        sup.as_tenant(c, b)
        c.execute(text("UPDATE rules SET severity = 'low' WHERE tenant_id = :t"), {"t": b})
    signed = export(eng, a)
    trust(eng, b, signed)
    out = run_import(eng, b, signed, sections=["toggles"])
    assert out["applied"]["toggles"]["changed"] == 1
    (r,) = rows(eng, b, "SELECT enabled FROM rules WHERE split_part(name, ':', 1) = :r AND tenant_id = :_t", r=rid)
    assert r["enabled"] is False
    # importing again is a no-change import, and what the pack leaves out is kept
    again = run_import(eng, b, signed, sections=["toggles"])
    assert again["applied"].get("toggles", {}).get("changed", 0) == 0
    assert len(rows(eng, b, "SELECT 1 FROM rule_pack_imports WHERE tenant_id = :_t")) == 1  # unique on (pack, version, sha256)


def test_authored_rules_and_promotions_arrive_as_gate_candidates_not_active(eng, a, b, gate):
    rid, rule = shipped()
    with eng.begin() as c:
        sup.as_tenant(c, a)
        c.execute(text("INSERT INTO rule_versions (tenant_id, rule_id, version, body, state) VALUES (:t, 'LR-000012', 1, "
                       "CAST(:b AS jsonb), 'active')"),
                  {"t": a, "b": json.dumps({"id": "LR-000012", "module": rule["module"], "check_class": "null_check",
                                            "field": rule.get("field", "MARA.MATNR"), "severity": "low",
                                            "message": "authored", "why_it_matters": "narrative"})})
        c.execute(text("INSERT INTO rules (tenant_id, name, description, module, category, severity, enabled, conditions, source) "
                       "VALUES (:t, :n, '', :m, 'promotion', 'low', true, '[]'::jsonb, 'promotion')"),
                  {"t": a, "n": f"{rid}: promoted", "m": rule["module"]})
    signed = export(eng, a)
    assert "LR-000012" in [x["rule_id"] for x in signed["sections"]["authored_rules"]]  # (a superuser sees every tenant's versions)
    assert "narrative" not in json.dumps(signed)
    trust(eng, b, signed)
    out = run_import(eng, b, signed, sections=["authored_rules", "promotions"])
    assert {(c.source, c.source_ref) for c in gate} == {("pack", "LR-000012"), ("pack", f"promotion:{rid}")}
    assert len(out["reviews"]) == 2
    assert rows(eng, b, "SELECT 1 FROM rule_versions WHERE rule_id = 'LR-000012' AND tenant_id = :_t") == []  # nothing active before the review
    assert rows(eng, b, "SELECT 1 FROM rules WHERE source = 'promotion' AND tenant_id = :_t") == []


def test_local_change_is_a_conflict_and_local_is_kept_by_default(eng, a, b, gate):
    from api.services import rule_pack
    from api.services.purge import Actor
    from checks import layers as L
    from checks.lifecycle import shipped_rules
    from sap.ddic import get_dictionary

    d = get_dictionary("s4hana")
    rid = next(k for k, (r, _p) in shipped_rules().items() if (L.rule_org_field(r, d) or "") and r.get("field"))
    actor = Actor(email="admin@example.test")
    for tid in (a, b):
        with sup.session(eng, tid) as s:
            lay = rule_pack.layer_save(s, tid, actor, layer_id=None, kind="country", code="ZA", name="ZA", countries=[])
            s.commit()
        if tid == a:
            with sup.session(eng, a) as s:
                rule_pack.entry_save(s, a, actor, rule_id=rid, layer_id=lay["id"], action="severity", severity="high", body=None, note=None)
                s.commit()
    signed = export(eng, a, layers=["global", "country:ZA"])
    trust(eng, b, signed)
    run_import(eng, b, signed, sections=["entries"])
    (e,) = rows(eng, b, "SELECT origin_pack, origin_version, severity FROM rule_layer_entries WHERE tenant_id = :_t")
    assert (e["origin_pack"], e["origin_version"], e["severity"]) == ("acme", "3", "high")
    with sup.session(eng, b) as s:  # a local edit leaves the origin and changes the content
        lid = s.execute(text("SELECT id::text FROM rule_layers WHERE code = 'ZA'")).scalar()
        rule_pack.entry_save(s, b, actor, rule_id=rid, layer_id=lid, action="severity", severity="low", body=None, note=None)
        s.execute(text("UPDATE rule_layer_entries SET origin_pack = 'acme', origin_version = '3', origin_hash = :h"),
                  {"h": rule_pack.entry_hash({"action": "severity", "severity": "high", "body": None})})
        s.commit()
        ov = rule_pack.overrides(s, b, rule_id=rid)
    assert ov[0]["changed_locally"] is True and ov[0]["differs_from"] == "pack acme 3"
    # a newer version of the pack changes the entry: the local value is kept unless the importer takes it
    # the changed pack is unsigned (the flag lets the importer apply it): the diff and the conflict rules are what is tested
    newer = {k: v for k, v in signed.items() if k != "signature"}
    newer["pack"] = {**newer["pack"], "version": "4"}
    newer["sections"]["entries"][0]["severity"] = "critical"
    kept = run_import_unverified(eng, b, newer)
    assert kept["applied"]["entries"]["skipped"] == 1 and kept["conflicts"][0]["changed_locally"] is True
    assert rows(eng, b, "SELECT severity FROM rule_layer_entries WHERE tenant_id = :_t")[0]["severity"] == "low"
    took = run_import_unverified(eng, b, newer, take=[f"entries:country:ZA:{rid}"])
    assert took["applied"]["entries"]["changed"] == 1
    assert rows(eng, b, "SELECT severity FROM rule_layer_entries WHERE tenant_id = :_t")[0]["severity"] == "critical"


def run_import_unverified(eng, tid, doc, take=None):
    from api.config import settings
    from api.services import rule_pack
    from api.services.purge import Actor

    old = settings.pack_allow_unsigned
    settings.pack_allow_unsigned = True
    try:
        with sup.session(eng, tid) as s:
            out = rule_pack.import_with(s, tid, doc, Actor(email="admin@example.test"), take=take)
            s.commit()
        return out
    finally:
        settings.pack_allow_unsigned = old


def test_unknown_shipped_rule_is_skipped_and_named(eng, a, b, gate):
    rid, rule = shipped()
    doc = {"format": "meridian.rule-pack", "version": 1, "pack": {"id": "x", "version": "1", "layers": ["global"]},
           "sections": {"toggles": [{"rule_id": "ZZ999999", "module": "vendor_master", "enabled": False, "severity": None}]}}
    out = run_import_unverified(eng, b, doc)
    assert out["unknown_rules"] == ["ZZ999999"] and out["applied"]["toggles"]["skipped"] == 1
    assert rows(eng, b, "SELECT 1 FROM rules WHERE split_part(name, ':', 1) = 'ZZ999999' AND tenant_id = :_t") == []


def test_entry_on_a_table_without_an_org_field_is_refused(eng, a):
    from api.services import rule_pack
    from api.services.purge import Actor
    from checks.lifecycle import shipped_rules

    rid = next(k for k, (r, _p) in shipped_rules().items() if str(r.get("field", "")).startswith("MARA."))
    actor = Actor(email="admin@example.test")
    with sup.session(eng, a) as s:
        lay = rule_pack.layer_save(s, a, actor, layer_id=None, kind="country", code="ZA", name="ZA", countries=[])
        with pytest.raises(rule_pack.PackError, match="only be set globally"):
            rule_pack.entry_save(s, a, actor, rule_id=rid, layer_id=lay["id"], action="disable", severity=None, body=None, note=None)


def test_record_contracts_arrive_as_draft_contracts(eng, a, b, gate):
    term = {"module": "material_master", "clauses": [{"id": "c1", "field": "MARA.MATKL", "mandatory": True}]}
    with eng.begin() as c:
        sup.as_tenant(c, a)
        c.execute(text("INSERT INTO contracts (id, tenant_id, name, producer, consumer, status, record_contract) "
                       "VALUES (gen_random_uuid(), :t, 'Materials', 'SAP', 'MDM', 'active', CAST(:r AS jsonb))"),
                  {"t": a, "r": json.dumps(term)})
    signed = export(eng, a)
    trust(eng, b, signed)
    out = run_import(eng, b, signed, sections=["record_contracts"])
    assert out["applied"]["record_contracts"]["added"] == 1
    (c,) = rows(eng, b, "SELECT status, record_contract FROM contracts WHERE name = 'Materials' AND tenant_id = :_t")
    assert c["status"] == "draft" and c["record_contract"]["clauses"][0]["id"] == "c1"


def test_private_key_is_encrypted_and_never_returned(eng, a):
    from api.routes import rule_packs
    from api.services import rule_pack

    uid = sup.user(eng, a, "admin2")
    signed = export(eng, a)
    (k,) = rows(eng, a, "SELECT key_id, public_key, private_key_enc FROM pack_signing_keys WHERE tenant_id = :_t")
    assert k["private_key_enc"] and k["private_key_enc"] != k["public_key"] and k["key_id"] == signed["signature"]["key_id"]
    assert k["private_key_enc"] not in json.dumps(signed)
    app, aeng = sup.route_app(eng, a, [rule_packs.router], {uid: "admin2"})

    async def call():
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://t") as c:
            r = await c.get("/api/v1/rule-packs/keys", headers=sup.headers(uid))
            e = await c.post("/api/v1/rule-packs/export", headers=sup.headers(uid), json={"pack_id": "acme", "pack_version": "4"})
            return r, e

    r, e = sup.go(call(), aeng)
    assert r.status_code == 200 and "private" not in json.dumps(r.json()) and r.json()["own"]["key_id"] == k["key_id"]
    assert e.status_code == 200 and e.headers["X-Meridian-Pack-Sha256"] == rule_pack.sha256_of(e.json())
    assert len(rows(eng, a, "SELECT 1 FROM audit_log WHERE action = 'rule_pack.export' AND tenant_id = :_t")) >= 1
    assert len(rows(eng, a, "SELECT 1 FROM rule_pack_exports WHERE tenant_id = :_t")) >= 1


def test_policy_state_round_trips_over_the_async_session(eng, a, b):
    import asyncio

    from sqlalchemy.ext.asyncio import AsyncSession, create_async_engine

    from api.services import policy_packs

    pid = policy_packs.catalogue()[0]["id"]
    cls = policy_packs.catalogue()[0]["classes"][0]["id"]

    async def go():
        aeng = create_async_engine(eng.url.set(drivername="postgresql+asyncpg"))
        try:
            async with AsyncSession(aeng) as db:
                await db.execute(text("SELECT set_config('app.tenant_id', :t, false)"), {"t": a})
                await policy_packs.apply(db, a, policy_packs.pack(pid), None, "x")
                await policy_packs.set_gate(db, a, pid, cls, "high", None, "x")
                await db.commit()
                state = await policy_packs.export_state(db, a)
                await db.execute(text("SELECT set_config('app.tenant_id', :t, false)"), {"t": b})
                out = await policy_packs.import_state(db, b, {**state, "applied": [*state["applied"], "nope"]}, None, "y")
                await db.commit()
                return state, out, await policy_packs.export_state(db, b)
        finally:
            await aeng.dispose()

    state, out, after = asyncio.run(go())
    assert state["applied"] == [pid] and state["gates"] == [{"pack_id": pid, "class_id": cls, "min_severity": "high"}]
    assert out["applied"] == [pid] and out["gates"] == 1 and out["unknown"] == ["nope"]
    assert after == state
