"""Fix-after-create mining (docs/phase2/W3-process-spec.md section 8): creates then changes within N days, by role,
to what value, and the candidate rules they support."""
from __future__ import annotations

import pandas as pd
import pytest

from api.services import fix_mining
from tests import w3b_support as w


def _run(monkeypatch, cdhdr, cdpos, usr02=None, master=None, days=14, min_records=1, min_users=1, session=None):
    w.settings(monkeypatch, process_evidence={"fix_after_create_days": days}, rule_mining={"min_records": min_records},
               blast={"min_users": min_users})
    ev = w.Evidence(monkeypatch, cdhdr, cdpos, usr02, master)
    s = session or w.FakeSession()
    out = fix_mining.build_patterns(ev.con, s, dict(w.RUN))
    return out, s.rows.get("fix_after_create_patterns", [])


def _created(oid, cn="C", user="ALICE", day="20251101", tcode="MM01"):
    return w.hdr("MATERIAL", oid, f"{cn}{oid}", user, day, tcode, "I"), w.pos("MATERIAL", oid, f"{cn}{oid}", "MARA", "KEY", "I")


def _fix(oid, day, user="ALICE", cn="F", fname="MATKL", old="", new="FERT", tcode="MM02", tab="MARA", oc="MATERIAL"):
    return w.hdr(oc, oid, f"{cn}{oid}", user, day, tcode, "U"), w.pos(oc, oid, f"{cn}{oid}", tab, fname, "U", old, new)


def _pair(rows):
    return [h for h, _ in rows], [p for _, p in rows]


def test_blank_then_filled_within_window(monkeypatch):
    rows = [_created("1"), _fix("1", "20251104"),  # three days later: counts
            _created("2"), _fix("2", "20251201"),  # 30 days later: does not
            _created("3"), (w.hdr("MATERIAL", "3", "C3", "ALICE", "20251101", "MM01", "I"),  # change inside the creating document
                            w.pos("MATERIAL", "3", "C3", "MARA", "MATKL", "U", "", "FERT"))]
    h, p = _pair(rows)
    out, got = _run(monkeypatch, h, p)
    assert out["status"] == "ok" and out["creates"] == 3
    (r,) = [g for g in got if g["fld"] == "MATKL"]
    assert (r["pat"], r["n"], r["cw"], r["vn"], r["vo"]) == ("blank_then_filled", 1, 3, "FERT", "")
    assert r["md"] == 3 and r["sk"] == ["1"]


def test_only_the_first_change_counts_and_other_days_window(monkeypatch):
    rows = [_created("1"), _fix("1", "20251102", cn="F", new="FERT"), _fix("1", "20251103", cn="G", old="FERT", new="HALB")]
    h, p = _pair(rows)
    _, got = _run(monkeypatch, h, p)
    assert [(g["pat"], g["vn"]) for g in got] == [("blank_then_filled", "FERT")]
    _, none = _run(monkeypatch, h, p, days=0)
    assert none == []


def test_value_corrected_pattern_and_roles(monkeypatch):
    users = [{"BNAME": "ALICE", "USTYP": "A", "CLASS": "BUYERS"}, {"BNAME": "BOB", "USTYP": "A", "CLASS": "PLANNERS"}]
    rows = [_created("1"), _fix("1", "20251103", "ALICE", fname="MEINS", old="ST", new="EA"),
            _created("2"), _fix("2", "20251105", "ALICE", fname="MEINS", old="ST", new="EA"),
            _created("3"), _fix("3", "20251107", "BOB", fname="MEINS", old="ST", new="EA"),
            _created("4"), _fix("4", "20251111", "BOB", fname="MEINS", old="ST", new="EA")]
    h, p = _pair(rows)
    _, got = _run(monkeypatch, h, p, users, min_records=2)
    (r,) = [g for g in got if g["fld"] == "MEINS"]
    assert (r["pat"], r["vo"], r["vn"], r["n"], r["cw"]) == ("value_corrected", "ST", "EA", 4, 4)
    assert r["md"] == 5.0 and r["su"] == 0.5 and r["tc"] == "MM01" and r["tf"] == "MM02"
    assert __import__("json").loads(r["br"]) == {"BUYERS": 2, "PLANNERS": 2}
    assert len(r["sk"]) == 4 and "ALICE" not in repr(r) and "BOB" not in repr(r)


def test_left_unfixed_from_master_snapshot(monkeypatch):
    rows = [_created("1"), _fix("1", "20251103"), _created("2"), _fix("2", "20251104"), _created("3")]
    h, p = _pair(rows)
    master = {"MARA": pd.DataFrame({"MATNR": ["1", "2", "3"], "MATKL": ["FERT", "", "  "]})}
    _, got = _run(monkeypatch, h, p, master=master)
    (r,) = got
    assert r["cw"] == 3 and r["lu"] == 2  # objects 2 and 3 still blank
    _, got = _run(monkeypatch, h, p)  # no sealed snapshot: unknown, never zero
    assert got[0]["lu"] is None
    cands = fix_mining.source_candidates([{"table_name": "MARA", "field": "MATKL", "pattern": "blank_then_filled",
                                           "value_new": "FERT", "records": 5, "left_unfixed": None, "created_in_window": 9}],
                                         2, {"MARA": "material_master"}, __import__("sap.ddic").ddic.dictionary_for_system("ecc"))
    assert cands[0]["confidence"] is None


def test_masked_or_rare_values_are_not_stored(monkeypatch):
    kna = lambda oid: (w.hdr("DEBI", oid, f"C{oid}", "ALICE", "20251101", "XD01", "I"), w.pos("DEBI", oid, f"C{oid}", "KNA1", "KEY", "I"))
    rows = [kna("10"), _fix("10", "20251103", fname="STCD1", old="", new="9001", tab="KNA1", oc="DEBI"),
            kna("11"), _fix("11", "20251103", fname="STCD1", old="", new="9001", tab="KNA1", oc="DEBI"),
            _created("1"), _fix("1", "20251103", fname="MATKL", new="RARE"),
            _created("2"), _fix("2", "20251103", fname="MATKL", new="FERT"), _created("3"), _fix("3", "20251103", fname="MATKL", new="FERT"),
            _created("4"), _fix("4", "20251103", fname="MEINS", old="ST", new="•••")]
    h, p = _pair(rows)
    _, got = _run(monkeypatch, h, p, min_records=2)
    by = {(g["fld"], g["vk"] != ""): g for g in got}
    assert by[("STCD1", False)]["vn"] is None and by[("STCD1", False)]["n"] == 2  # sensitive: counted, not stored
    assert by[("MATKL", True)]["vn"] == "FERT" and by[("MATKL", True)]["n"] == 2
    assert by[("MATKL", False)]["vn"] is None and by[("MATKL", False)]["n"] == 1  # rare value folded into the field's row
    assert by[("MEINS", False)]["vn"] is None  # masked value
    assert "9001" not in repr(got) and "RARE" not in repr(got)


def test_values_off_or_missing_is_skipped(monkeypatch):
    w.settings(monkeypatch)
    ev = w.Evidence(monkeypatch, [], [])
    assert fix_mining.build_patterns(ev.con, w.FakeSession(), {**w.RUN, "values_mode": "off"})["status"] == "skipped"
