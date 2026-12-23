"""A landed evidence pack: the same totals on the target extract (docs/phase2/W4-programme-spec.md section 8.3)."""
from __future__ import annotations

import pandas as pd

from api.services import evidence
from tests.test_evidence_support import (PG, build_and_seal, owner, q, s, seed_export, seed_reconciliation,  # noqa: F401
                                         session, store, target_extract)

pytestmark = PG


def land(owner, s, monkeypatch, kna1_keys, knb1_rows):
    ex = seed_export(owner, s)
    handover = build_and_seal(owner, s, ex["export_id"])
    tables = {
        "KNA1": pd.DataFrame({"KNA1.KUNNR": kna1_keys, "KNA1.NAME1": ["x"] * len(kna1_keys)}).astype("string"),
        "KNB1": pd.DataFrame({"KNB1.KUNNR": [r[0] for r in knb1_rows], "KNB1.BUKRS": [r[1] for r in knb1_rows],
                              "KNB1.AKONT": ["140000"] * len(knb1_rows)}).astype("string")}
    target_extract(monkeypatch, tables)
    rid = seed_reconciliation(owner, s, ex["run_id"], tables)
    with session(owner, s["tid"]) as ses:
        manifest, atts = evidence.build_landed(ses, s["tid"], ex["export_id"], rid)
        pack = evidence.seal(ses, s["tid"], manifest, atts, None)
        ses.commit()
    return handover, pack


FULL_B = [("1000", "1000"), ("1001", "1000"), ("1002", "1000"), ("1002", "2000")]


def test_all_records_landed_agree(s, owner, monkeypatch):
    handover, pack = land(owner, s, monkeypatch, ["1000", "1001", "1002"], FULL_B)
    land_ = pack["manifest"]["landed"]
    assert pack["edition"] == "landed" and pack["totals_agree"] is True and land_["totals_agree"] is True
    assert pack["supersedes"] == handover["id"]
    by = {(o["table"], o["org_unit"]): o for o in handover["manifest"]["objects"]}
    for o in land_["objects"]:
        assert o["key_hash_total_found"] == by[(o["table"], o["org_unit"])]["key_hash_total"]
        assert o["expected"] == o["found"] and o["missing"] == 0


def test_one_missing_record_disagrees_with_the_figures_on_both_sides(s, owner, monkeypatch):
    _, pack = land(owner, s, monkeypatch, ["1000", "1001"], FULL_B)
    assert pack["totals_agree"] is False
    o = next(o for o in pack["manifest"]["landed"]["objects"] if o["table"] == "KNA1")
    assert (o["expected"], o["found"], o["missing"], o["totals_agree"]) == (3, 2, 1, False)


def test_alpha_padding_on_the_target_does_not_break_the_key_hash_total(s, owner, monkeypatch):
    _, pack = land(owner, s, monkeypatch, ["0000001000", "0000001001", "0000001002"],
                   [("0000001000", "1000"), ("0000001001", "1000"), ("0000001002", "1000"), ("0000001002", "2000")])
    assert pack["totals_agree"] is True
