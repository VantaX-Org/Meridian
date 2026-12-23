"""Key forecast database layer on real Postgres (docs/phase2/W2-semantic-spec.md section 16, lane B).

Covers scenarios, the sealed-snapshot check, the maker-checker of rules and overrides, and the erasure of overrides.
The engine itself (classes, ranges, files) is tested without Postgres in tests/test_key_forecast.py. Skipped without
MERIDIAN_TEST_DB_URL; not run in the environment that built it (no local Postgres).
"""
from __future__ import annotations

import json
import os
import uuid

import pytest
from sqlalchemy import text

from tests import test_replay_support as sup

pytestmark = pytest.mark.skipif(not os.getenv("MERIDIAN_TEST_DB_URL"), reason="requires MERIDIAN_TEST_DB_URL")


@pytest.fixture
def w():
    eng = sup.owner_engine()
    tid = sup.tenant(eng)
    with eng.begin() as c:
        sup.as_tenant(c, tid)
        sysid = [str(c.execute(text("INSERT INTO sap_systems (tenant_id, name, system_type, base_url) "
                                    "VALUES (:t, :n, 'ecc', 'https://x.test') RETURNING id"),
                               {"t": tid, "n": f"s{i}-{uuid.uuid4().hex[:6]}"}).scalar()) for i in range(2)]
    return type("W", (), {"eng": eng, "tid": tid, "src": sysid[0], "tgt": sysid[1]})()


def body(w, name="forecast"):
    return {"name": name, "kind": "system", "target": {"system_id": w.tgt}, "sources": [{"system_id": w.src}],
            "objects": ["customer"]}


def actor(uid=None, label="a@example.test"):
    from api.services.purge import Actor
    return Actor(user_id=uid, email=label, method="API", path="test")


def test_scenario_crud_and_unique_name(w):
    from api.services import key_forecast as kf
    with sup.session(w.eng, w.tid) as s:
        one = kf.create_scenario(s, w.tid, body(w), actor())
        s.commit()
        assert one["status"] == "draft" and one["objects"] == ["customer"]
        with pytest.raises(kf.KeyForecastError) as e:
            kf.create_scenario(s, w.tid, body(w), actor())
        assert e.value.status == 409
        s.rollback()
        with pytest.raises(kf.KeyForecastError) as e:
            kf.create_scenario(s, w.tid, {**body(w, "x"), "objects": ["bogus"]}, actor())
        assert e.value.status == 400
        s.rollback()
        assert kf.list_scenarios(s, w.tid)["items"][0]["id"] == one["id"]


def test_unsealed_side_is_409(w):
    from api.services import key_forecast as kf
    with sup.session(w.eng, w.tid) as s:
        one = kf.create_scenario(s, w.tid, body(w), actor())
        s.commit()
        with pytest.raises(kf.KeyForecastError) as e:
            kf.request_run(s, w.tid, one["id"], actor())
        assert e.value.status == 409


def test_proposer_cannot_confirm_own_rule_but_system_proposal_can_be_confirmed(w):
    from api.services import key_forecast as kf
    maker, checker = sup.user(w.eng, w.tid, "maker"), sup.user(w.eng, w.tid, "checker")
    with sup.session(w.eng, w.tid) as s:
        one = kf.create_scenario(s, w.tid, body(w), actor())
        rule = kf.set_rule(s, w.tid, one["id"], {"object": "customer", "source_system_id": w.src, "group_value": "0001",
                                                 "strategy": "offset", "params": {"offset": 10000}},
                           actor(maker, "maker@example.test"))
        s.commit()
        own = kf.decide_rules(s, w.tid, [rule["id"]], "confirm", actor(maker, "maker@example.test"))
        assert own["updated"] == 0 and own["skipped"]
        other = kf.decide_rules(s, w.tid, [rule["id"]], "confirm", actor(checker, "checker@example.test"))
        assert other["updated"] == 1
        s.execute(text("INSERT INTO key_mapping_rules (tenant_id, scenario_id, object, source_system_id, group_value, "
                       "strategy, params, proposed_by_label) VALUES (:t, :s, 'customer', :y, '0002', 'keep', '{}', 'system')"),
                  {"t": w.tid, "s": one["id"], "y": w.src})
        rid = str(s.execute(text("SELECT id FROM key_mapping_rules WHERE group_value = '0002'")).scalar())
        assert kf.decide_rules(s, w.tid, [rid], "confirm", actor(maker, "maker@example.test"))["updated"] == 1


def test_erasure_removes_subject_from_overrides(w):
    from api.services import key_forecast as kf, semantic_erasure
    with sup.session(w.eng, w.tid) as s:
        one = kf.create_scenario(s, w.tid, body(w), actor())
        for sk, tk in (("0000001000", "0000007000"), ("0000002000", None)):
            s.execute(text("INSERT INTO key_mapping_overrides (tenant_id, scenario_id, object, source_system_id, source_key, "
                           "action, target_key) VALUES (:t, :s, 'customer', :y, :k, 'map_to_existing', :tk)"),
                      {"t": w.tid, "s": one["id"], "y": w.src, "k": sk, "tk": tk})
        out = semantic_erasure.erase_subject(s, w.tid, ["0000007000"])
        assert out == {"key_mapping_overrides": 1}
        left = [r[0] for r in s.execute(text("SELECT source_key FROM key_mapping_overrides"))]
        assert left == ["0000002000"]
