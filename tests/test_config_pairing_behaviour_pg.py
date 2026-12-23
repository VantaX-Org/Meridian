"""Lane D on Postgres: behaviour matches and conflicts through config_pairing.propose (migration 219)."""
from __future__ import annotations

import uuid

import pytest
from sqlalchemy import text
from sqlalchemy.orm import Session

from api.services import config_pairing as cp
from tests.test_config_pairing_pg import _load, _system, _tenant, app_engine, pg  # noqa: F401

ATTRS = {"VBTYP": "C", "NRIV": "01", "FKARV": "F2", "LFARV": "LF", "TXTGR": "01", "KALSM": "RVAA01"}


def _it(key: str, **v) -> tuple[str, str, dict]:
    k, val = key.split("=")
    return ("TVAK", key, {k: val, **v})


def _world(app_engine, source_items, target_items):
    owner, app = app_engine
    tid = _tenant(owner)
    tgt = _system(app, tid, "S4D", "s4hana_onprem", "target")
    src = _system(app, tid, "PRD", "ecc", target=tgt)
    _load(app, tid, src, source_items)
    _load(app, tid, tgt, target_items)
    return app, tid, src


def _ses(app, tid) -> Session:
    s = Session(app)
    s.execute(text("SELECT set_config('app.tenant_id', :t, false)"), {"t": tid})
    return s


def _rows(s, tid):
    return s.execute(text("SELECT target_field, source_value, target_value, status, match_basis, evidence "
                          "FROM transfer_value_mappings WHERE tenant_id = CAST(:t AS uuid)"), {"t": tid}).all()


@pg
def test_behaviour_match_needs_margin_and_attributes(app_engine):
    app, tid, src = _world(app_engine, [_it("AUART=ZNEW", TXT30="Contract", **ATTRS)],
                           [_it("AUART=ZYYY", TXT30="Zzz", **ATTRS),
                            _it("AUART=ZOTH", TXT30="Q", **{k: "9" + v for k, v in ATTRS.items()})])
    s = _ses(app, tid)
    out = cp.propose(s, tid, src)
    s.commit()
    assert (out["proposed"], out["conflicts"]) == (1, 0)
    (field, sv, tv, status, basis, ev), = _rows(s, tid)
    assert (field, sv, tv, status, basis) == ("TVAK.AUART", "ZNEW", "ZYYY", "proposed", "behaviour")
    assert ev["behaviour_score"] == 1.0 and ev["configured"]["agree"] and ev["configured"]["differ"] == []
    assert "evidence_runs" in ev and "Contract" not in str(ev)  # names and scores only
    assert s.execute(text("SELECT count(*) FROM stewardship_queue WHERE item_type = 'config_value_match'")).scalar() == 1
    # a second run proposes nothing new
    assert cp.propose(s, tid, src)["proposed"] == 0
    s.close()
    # a close runner-up or too few attributes: nothing is proposed
    app2, tid2, src2 = _world(app_engine, [_it("AUART=ZNEW", **ATTRS)],
                              [_it("AUART=ZYYY", **ATTRS), _it("AUART=ZYYZ", **ATTRS)])
    s2 = _ses(app2, tid2)
    assert cp.propose(s2, tid2, src2)["proposed"] == 0
    s2.close()
    app3, tid3, src3 = _world(app_engine, [_it("AUART=ZNEW", VBTYP="C")], [_it("AUART=ZYYY", VBTYP="C")])
    s3 = _ses(app3, tid3)
    assert cp.propose(s3, tid3, src3)["proposed"] == 0
    s3.close()


@pg
def test_same_name_different_behaviour_is_a_conflict_not_a_proposal(app_engine):
    other = {k: "Q" + v for k, v in ATTRS.items()}
    app, tid, src = _world(app_engine, [_it("AUART=or", TXT30="Standard", **ATTRS)],
                           [_it("AUART=OR", TXT30="Standard", **other)])
    s = _ses(app, tid)
    out = cp.propose(s, tid, src)
    s.commit()
    assert (out["proposed"], out["conflicts"]) == (0, 1)
    assert _rows(s, tid) == []
    rec = s.execute(text("SELECT ai_recommendation FROM stewardship_queue WHERE item_type = 'config_value_match'")).scalar()
    assert "Same name, different behaviour: check before mapping" in rec
    assert cp.propose(s, tid, src)["conflicts"] == 0  # one open item per pair
    cmp = cp.compare(s, src, "TVAK")["rows"][0]
    assert cmp["conflict"] is True and cmp["basis"] == "key" and cmp["proposable"] is False
    s.close()


@pg
def test_existing_statuses_unchanged_without_behaviour(app_engine):
    app, tid, src = _world(
        app_engine,
        [("T077K", "KTOKK=kred2", {"KTOKK": "kred2", "TXT30": "Second"}),
         ("T077K", "KTOKK=LIEF", {"KTOKK": "LIEF", "TXT30": "Supplier"})],
        [("T077K", "KTOKK=KRED2", {"KTOKK": "KRED2", "TXT30": "Other"}),
         ("T077K", "KTOKK=SUPL", {"KTOKK": "SUPL", "TXT30": "Supplier"})])
    s = _ses(app, tid)
    out = cp.propose(s, tid, src)
    s.commit()
    assert (out["proposed"], out["conflicts"]) == (2, 0)
    got = {r[1]: (r[3], r[4]) for r in _rows(s, tid)}
    assert got == {"kred2": ("proposed", "key"), "LIEF": ("proposed", "name")}
    s.close()


@pg
def test_manual_rows_keep_a_null_basis(app_engine):
    owner, app = app_engine
    tid = _tenant(owner)
    s = _ses(app, tid)
    s.execute(text("INSERT INTO transfer_value_mappings (id, tenant_id, module, target_field, source_value, "
                   "target_value, status) VALUES (gen_random_uuid(), CAST(:t AS uuid), 'mm', 'MARA.MTART', 'A', 'B', "
                   "'proposed')"), {"t": tid})
    assert _rows(s, tid)[0][4] is None
    s.close()
