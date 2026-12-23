"""Lane D: value mapping by behaviour (docs/phase2/W3-process-spec.md section 11)."""
from __future__ import annotations

import pytest

from api.services import config_pairing as cp
from api.services import value_behaviour as vb
from sap.config_snapshot import ConfigItem
from sap.ddic import dictionary_for_system


def _item(key: str, **vals) -> ConfigItem:
    k, v = key.split("=")
    return ConfigItem("TVAK", key, {k: v, **vals})


ATTRS = {"VBTYP": "C", "NRIV": "01", "FKARV": "F2", "LFARV": "LF", "TXTGR": "01", "KALSM": "RVAA01"}


def test_configured_similarity_ignores_key_and_description():
    a = {"AUART": "OR", "TXT30": "Standard order", "MANDT": "100", **ATTRS}
    b = {"AUART": "ZOR", "TXT30": "Something else", "MANDT": "200", **ATTRS}
    assert vb.configured_similarity(a, b, {"AUART", "TXT30", "MANDT"}) == (1.0, 6)
    b["KALSM"] = "OTHER"
    assert vb.configured_similarity(a, b, {"AUART", "TXT30", "MANDT"}) == (round(5 / 6, 4), 6)
    # attributes on one side only are not compared; leading zeros and case do not matter
    assert vb.configured_similarity({"X": "001", "Y": "a"}, {"X": "1", "Z": "b"}, set()) == (1.0, 1)
    assert vb.configured_similarity({}, {"X": "1"}, set()) == (0.0, 0)


def _profile(**over):
    p = {"share": 0.40, "amount_quartiles": [0.25, 0.25, 0.25, 0.25],
         "context": {"VKORG": [0.7, 0.3]}, "flow": {"delivered": 0.9, "billed": 0.8}}
    p.update(over)
    return p


def test_observed_similarity_per_feature():
    score, detail = vb.observed_similarity(_profile(), _profile())
    assert score == 1.0 and [d["feature"] for d in detail] == [
        "share", "amount_quartiles", "context.VKORG", "flow.billed", "flow.delivered"]
    # one rate differs by 0.25: the mean of five features drops by 0.25 / 5
    score, _ = vb.observed_similarity(_profile(), _profile(flow={"delivered": 0.65, "billed": 0.8}))
    assert score == pytest.approx(1 - 0.25 / 5)
    # a distribution is compared by total variation distance, labels are gone
    score, detail = vb.observed_similarity(_profile(), _profile(context={"VKORG": [1.0]}))
    assert {d["feature"]: d["similarity"] for d in detail}["context.VKORG"] == pytest.approx(0.7)
    # a feature only one side has is left out; nothing in common scores 0
    assert vb.observed_similarity({"share": 0.1}, {"flow": {"billed": 1.0}}) == (0.0, [])


def test_fields_are_in_the_dictionary():
    assert [f["field"] for f in vb.FIELDS] == [
        "VBAK.AUART", "EKKO.BSART", "LIKP.LFART", "VBRK.FKART", "BSIK.BLART", "BSID.BLART", "BSIK.ZLSCH",
        "BSIK.ZTERM", "BSID.ZTERM", "VBAP.PSTYV"]
    ddic = dictionary_for_system("ecc")
    for spec in vb.FIELDS:
        assert spec["field"] == f"{spec['table']}.{spec['name']}"
        missing = [c for c in vb.dictionary_columns(spec) if ddic.resolve(c) is None]
        assert not missing, (spec["field"], missing)
        assert spec["config_key"] in ddic.keys(spec["config_object"]), spec["config_object"]


def test_flow_follow_ons_are_in_the_dictionary():
    ddic = dictionary_for_system("ecc")
    for name, (it, hd, ik, hk, (vt, vf), fol) in vb.FLOW_OF.items():
        cols = [f"{it}.{k}" for k in ik] + [f"{hd}.{hk}", f"{vt}.{vf}"]
        for ft, fk, cond in fol.values():
            cols += [f"{ft}.{k}" for k in fk] + ([f"{ft}.{cond[0]}"] if cond else [])
        assert not [c for c in cols if ddic.resolve(c) is None], name


def test_profile_build_on_duckdb(monkeypatch):
    """A profile per value from snapshot-shaped tables: share, partners, amount buckets, context, follow-on rates."""
    import duckdb
    import pandas as pd

    from api.services import automation_settings, process_evidence

    con = duckdb.connect()
    vbak = pd.DataFrame({"VBAK.VBELN": [f"{i:010d}" for i in range(1, 9)],
                         "VBAK.AUART": ["OR"] * 6 + ["RE"] * 2, "VBAK.KUNNR": ["K1", "K1", "K2", "K3", "K4", "K5", "K6", "K6"],
                         "VBAK.NETWR": ["10", "20", "30", "40", "50", "60", "5", "6"],
                         "VBAK.ERDAT": ["20240101"] * 8, "VBAK.VKORG": ["1000"] * 5 + ["2000"] + ["1000"] * 2,
                         "VBAK.VTWEG": ["10"] * 8, "VBAK.SPART": ["00"] * 8})
    vbap = pd.DataFrame({"VBAP.VBELN": vbak["VBAK.VBELN"], "VBAP.POSNR": ["000010"] * 8})
    lips = pd.DataFrame({"LIPS.VGBEL": vbak["VBAK.VBELN"][:3], "LIPS.VGPOS": ["000010"] * 3})
    for name, df in (("VBAK", vbak), ("VBAP", vbap), ("LIPS", lips)):
        con.register(f"v_{name}", df)
    monkeypatch.setattr(process_evidence, "views", lambda con, session, run, tables: {
        t: f"v_{t}" for t in tables if t in ("VBAK", "VBAP", "LIPS")})
    monkeypatch.setattr(automation_settings, "load_sync", lambda s, t: {"rule_mining": {"min_records": 2}})
    spec = next(f for f in vb.FIELDS if f["field"] == "VBAK.AUART")
    views = {"VBAK": "v_VBAK", "VBAP": "v_VBAP", "LIPS": "v_LIPS"}
    rows, why = vb.profile_field(con, spec, views, 2)
    assert why is None and [r["value"] for r in rows] == ["OR", "RE"]
    orr = rows[0]
    assert orr["documents"] == 6 and orr["partners"] == 5 and orr["share"] == 0.75
    f = orr["features"]
    assert f["context"]["VKORG"] == [round(5 / 6, 6), round(1 / 6, 6)]
    assert f["flow"] == {"delivered": 0.5, "billed": 0.0} or f["flow"] == {"delivered": 0.5}
    assert len(f["amount_quartiles"]) == 4 and sum(f["amount_quartiles"]) == pytest.approx(1.0, abs=1e-4)
    # fewer documents than min_records: no profile
    rows, _ = vb.profile_field(con, spec, views, 7)
    assert rows == []


# ---- compare_object with behaviour (pure)

def _rows(source, target, **kw):
    return {r.source_key: r for r in cp.compare_object("TVAK", source, target, **kw)}


def test_behaviour_match_needs_margin_and_attributes():
    src = [_item("AUART=ZNEW", TXT30="Contract", **ATTRS)]
    # one target behaves alike, under another name: matched by behaviour
    tgt = [_item("AUART=ZYYY", TXT30="Zzz", **ATTRS), _item("AUART=ZOTH", TXT30="Q", **{**ATTRS, "VBTYP": "B", "NRIV": "09",
           "FKARV": "X", "LFARV": "Y", "TXTGR": "Z", "KALSM": "K"})]
    r = _rows(src, tgt)["AUART=ZNEW"]
    assert (r.status, r.basis, r.target_key, r.field, r.target_value) == ("behaviour_match", "behaviour", "AUART=ZYYY",
                                                                          "AUART", "ZYYY")
    assert r.behaviour_score == 1.0 and r.attributes_compared == 6 and r.proposable
    assert r.behaviour_detail["configured"]["differ"] == [] and "VBTYP" in r.behaviour_detail["configured"]["agree"]
    assert r.behaviour_detail["observed"] is None
    # a close runner-up (less than 0.10 lower) is no match: the pair is ambiguous
    tgt2 = tgt + [_item("AUART=ZYYZ", TXT30="Q", **ATTRS)]
    assert _rows(src, tgt2)["AUART=ZNEW"].status == "missing"
    # a runner-up a full step lower (1.0 against 0.83) leaves the best clear
    tgt3 = tgt + [_item("AUART=ZYYZ", TXT30="Q", **{**ATTRS, "KALSM": "K"})]
    assert _rows(src, tgt3)["AUART=ZNEW"].target_key == "AUART=ZYYY"
    # under five comparable attributes there is no behaviour match
    few = {k: ATTRS[k] for k in list(ATTRS)[:4]}
    assert _rows([_item("AUART=ZNEW", **few)], [_item("AUART=ZYYY", **few)])["AUART=ZNEW"].status == "missing"
    # below the minimum score
    low = [_item("AUART=ZYYY", **{**ATTRS, "VBTYP": "B", "NRIV": "09"})]
    assert _rows(src, low)["AUART=ZNEW"].status == "missing"
    assert _rows(src, low, behaviour_min=0.6)["AUART=ZNEW"].status == "behaviour_match"


def test_behaviour_uses_observed_profiles_when_both_systems_have_them():
    src = [_item("AUART=ZNEW", **ATTRS)]
    tgt = [_item("AUART=ZYYY", **ATTRS)]
    far = _profile(share=0.9, flow={"delivered": 0.0, "billed": 0.0})
    obs = ("AUART", {"ZNEW": _profile()}, {"ZYYY": far})
    r = _rows(src, tgt, observed=obs, behaviour_min=0.5)["AUART=ZNEW"]
    assert r.behaviour_detail["observed"]["score"] < 0.8 and r.behaviour_score < 0.9
    same = ("AUART", {"ZNEW": _profile()}, {"ZYYY": _profile()})
    assert _rows(src, tgt, observed=same)["AUART=ZNEW"].behaviour_score == 1.0


def test_same_name_different_behaviour_is_flagged_on_the_row():
    other = {k: "Q" + v for k, v in ATTRS.items()}
    r = _rows([_item("AUART=OR", TXT30="Standard", **ATTRS)], [_item("AUART=OR", TXT30="x")])  # exists: no check
    assert r["AUART=OR"].status == "exists" and not r["AUART=OR"].conflict
    r = _rows([_item("AUART=or", TXT30="Standard", **ATTRS)], [_item("AUART=OR", TXT30="Standard", **other)])
    row = r["AUART=or"]
    assert (row.status, row.basis, row.conflict, row.behaviour_score) == ("key_match", "key", True, 0.0)
    assert not row.proposable
    # the name differs and the behaviour agrees: still a plain description match, no conflict
    row = _rows([_item("AUART=Z1", TXT30="Standard order", **ATTRS)],
                [_item("AUART=Z2", TXT30="Standard order", **{**ATTRS, "KALSM": "ZZ"})])["AUART=Z1"]
    assert row.basis in ("behaviour", "name")


def test_existing_statuses_unchanged_without_behaviour():
    source = [ConfigItem("T077K", "KTOKK=KRED", {"KTOKK": "KRED", "TXT30": "Vendors"}),
              ConfigItem("T077K", "KTOKK=kred2", {"KTOKK": "kred2", "TXT30": "Second"}),
              ConfigItem("T077K", "KTOKK=LIEF", {"KTOKK": "LIEF", "TXT30": "Supplier"})]
    target = [ConfigItem("T077K", "KTOKK=KRED", {"KTOKK": "KRED", "TXT30": "Vendors"}),
              ConfigItem("T077K", "KTOKK=KRED2", {"KTOKK": "KRED2", "TXT30": "Other"}),
              ConfigItem("T077K", "KTOKK=SUPL", {"KTOKK": "SUPL", "TXT30": "Supplier"})]
    rows = {r.source_key: r for r in cp.compare_object("T077K", source, target)}
    assert [rows[k].status for k in ("KTOKK=KRED", "KTOKK=kred2", "KTOKK=LIEF")] == ["exists", "key_match", "desc_match"]
    assert (rows["KTOKK=kred2"].basis, rows["KTOKK=LIEF"].basis, rows["KTOKK=KRED"].basis) == ("key", "name", None)
    assert all(not r.conflict and r.behaviour_score is None for r in rows.values())
    assert cp.STATUSES.index("key_match") < cp.STATUSES.index("behaviour_match") < cp.STATUSES.index("desc_match")
