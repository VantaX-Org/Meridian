"""Learning from a comparison (spec 5.6 steps 5 to 7, section 13 lane A): counted rules, withdrawal, personal fields,
the message map and its half-share rule."""
from __future__ import annotations

import pandas as pd
import pytest
from sqlalchemy.orm import Session

from api.services.migration import shadow_load as sl
from api.services.migration import shadow_predictors as sp
from tests._w4a_seed import PG, CMAP, _as, compare_and_learn, engine, install, load_frame, log_csv, one, upload, world

pytestmark = PG
Z = "Z099"


@pytest.fixture(scope="module")
def eng():
    e = engine()
    yield e
    e.dispose()


@pytest.fixture(autouse=True)
def _env(tmp_path, monkeypatch):
    install(monkeypatch, tmp_path)


def _fails(n: int, cls="F2", no="123", text="Payment terms Z099 not defined"):
    return log_csv([(i, "E", cls, no, text) for i in range(n)])


def _rules(eng, t):
    return one(eng, t, "SELECT target_table, target_field, status, support, value_shown FROM load_learned_rules "
               "WHERE tenant_id = CAST(:t AS uuid)", t=t)


def test_eight_failures_with_one_value_make_a_rule_and_four_make_none(eng):
    w = world(eng, [Z] * 8 + ["0001"] * 8)           # eight carry Z099 and fail; the others load
    upload(eng, w, _fails(8))
    _, out = compare_and_learn(eng, w)
    assert out["rules_added"] == 1
    assert _rules(eng, w.t) == [("LFB1", "ZTERM", "active", 8, Z)]
    few = world(eng, [Z] * 4 + ["0001"] * 12)
    upload(eng, few, _fails(4))
    assert compare_and_learn(eng, few)[1]["rules_added"] == 0
    assert _rules(eng, few.t) == []


def test_the_next_run_predicts_the_learned_value_and_a_later_load_withdraws_the_rule(eng):
    w = world(eng, [Z] * 8 + ["0001"] * 8)
    upload(eng, w, _fails(8))
    compare_and_learn(eng, w)
    with eng.begin() as c:
        _as(c, w.t)
        s = Session(bind=c)
        rules = sl.learned_rules(s, w.t, None)
        key = sl._tenant_key(s, w.t)
    nxt = load_frame(["0001", Z, "0001"]).rename(columns={})
    preds = sp.learned({"LFB1": nxt}, rules, key)
    assert [p.record_key for p in preds] == ["LIFNR=S001"] and preds[0].predictor == "SL-LRN"
    # a later load in which a record carrying Z099 loads without a failure
    later = world(eng, [Z] + ["0001"] * 9, tenant=w.t)
    upload(eng, later, log_csv([(i, "E", "F2", "9", "Something else") for i in range(1, 6)]))
    _, out = compare_and_learn(eng, later)
    assert out["rules_withdrawn"] == 1
    assert one(eng, w.t, "SELECT status, contradicted FROM load_learned_rules WHERE tenant_id = CAST(:t AS uuid)", t=w.t) == [("withdrawn", 1)]


def test_a_personal_field_stores_no_value(eng):
    # LFA1.NAME1 is personal: eight suppliers with one name fail, and the rule holds a digest, never the name
    n = 8
    frame = pd.DataFrame({"LIFNR": [f"{i:010d}" for i in range(n + 8)], "NAME1": ["Acme Ltd"] * n + [f"Other {i}" for i in range(8)],
                          "SOURCE_RECORD": [f"LIFNR=S{i:03d}" for i in range(n + 8)], "SOURCE_TABLE": ["LFA1"] * (n + 8)})
    w = world(eng, ["0001"] * (n + 8), load={"LFA1": frame})
    lid = upload(eng, w, b"LIFNR,Type,Class,No,Text\n" + "".join(f"{i:010d},E,F2,7,Bad name\n" for i in range(n)).encode(),
           {"key": ["LIFNR"], "msg_type": "Type", "msg_class": "Class", "msg_no": "No", "msg_text": "Text"}, "LFA1")
    assert one(eng, w.t, "SELECT status, error_detail FROM load_logs WHERE id = CAST(:i AS uuid)", i=lid) == [("parsed", None)]
    _, out = compare_and_learn(eng, w)
    assert out["rules_added"] == 1
    assert one(eng, w.t, "SELECT target_field, value_shown IS NULL, length(value_digest) FROM load_learned_rules "
                         "WHERE tenant_id = CAST(:t AS uuid)", t=w.t) == [("NAME1", True, 32)]


def test_the_message_map_shows_the_message_a_majority_of_confirmed_failures_carry(eng):
    w = world(eng, ["0001"] * 10, {i: "Z099" for i in range(6)})
    rows = [(i, "E", "F2", "123", "two of six") for i in range(2)] + [(i, "E", "F2", "999", "four of six") for i in range(2, 6)]
    upload(eng, w, log_csv(rows))
    _, out = compare_and_learn(eng, w)
    assert out["message_maps"] == 2
    with eng.begin() as c:
        _as(c, w.t)
        got = sl.expected_messages(Session(bind=c), w.t, None)
    assert list(got) == [("SL-CT", "LFB1", "ZTERM")]
    assert got[("SL-CT", "LFB1", "ZTERM")]["number"] == "999"      # four of six; two of six is under one half
