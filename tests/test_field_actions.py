"""L6 field actions (docs/phase2/W3-process-spec.md section 6): change documents to table fields, by transaction and
user group, with no user name leaving the build."""
from __future__ import annotations

import pytest

from api.services.process_discovery import field_actions
from tests import w3b_support as w


def _build(monkeypatch, cdhdr, cdpos, usr02=None, doc=None, min_users=2, prefixed=False):
    w.settings(monkeypatch, blast={"min_users": min_users})
    w.no_model(monkeypatch, doc)
    ev = w.Evidence(monkeypatch, cdhdr, cdpos, usr02, prefixed=prefixed)
    s = w.FakeSession()
    out = field_actions.build(ev.con, s, dict(w.RUN))
    return out, s.rows.get("field_actions", [])


USERS = [{"BNAME": "ALICE", "USTYP": "A", "CLASS": "BUYERS"}, {"BNAME": "BOB", "USTYP": "A", "CLASS": "BUYERS"},
         {"BNAME": "CARL", "USTYP": "A", "CLASS": "BUYERS"}]


def test_change_indicators_map_to_actions(monkeypatch):
    cdhdr = [w.hdr("MATERIAL", "1", "C1", "ALICE", "20251101", "MM01", "I"), w.hdr("MATERIAL", "1", "C2", "ALICE", "20251102", "MM02", "U"),
             w.hdr("MATERIAL", "2", "C3", "ALICE", "20251103", "MM02", "U"), w.hdr("MATERIAL", "3", "C4", "ALICE", "20251104", "MM06", "D")]
    cdpos = [w.pos("MATERIAL", "1", "C1", "MARA", "KEY", "I"), w.pos("MATERIAL", "1", "C2", "MARA", "MATKL", "U", "A", "B"),
             w.pos("MATERIAL", "2", "C3", "MARA", "BISMT", "J", "", "X"), w.pos("MATERIAL", "2", "C3", "MARA", "NTGEW", "E", "5", ""),
             w.pos("MATERIAL", "3", "C4", "MARA", "KEY", "D")]
    out, rows = _build(monkeypatch, cdhdr, cdpos, USERS)
    got = {(r["tab"], r["fld"], r["act"]) for r in rows}
    assert got == {("MARA", "KEY", "create"), ("MARA", "MATKL", "change"), ("MARA", "BISMT", "change"),
                   ("MARA", "NTGEW", "change"), ("MARA", "KEY", "delete")}
    assert out["rows"] == 5 and out["status"] == "ok"
    assert next(r for r in rows if r["act"] == "create")["fld"] == "KEY"  # a create is table grain


def test_counts_roles_and_last_date(monkeypatch):
    cdhdr, cdpos = [], []
    for i, (oid, user, day) in enumerate([("1", "ALICE", "20251101"), ("2", "BOB", "20251115"), ("3", "BOB", "20251120")]):
        cdhdr.append(w.hdr("MATERIAL", oid, f"C{i}", user, day, "MM02", "U"))
        cdpos.append(w.pos("MATERIAL", oid, f"C{i}", "MARA", "MATKL", "U", "A", "B"))
    out, rows = _build(monkeypatch, cdhdr, cdpos, USERS, min_users=2)
    (r,) = rows
    assert (r["tc"], r["role"], r["ut"]) == ("MM02", "BUYERS", "A")
    assert (r["ev"], r["ob"], r["us"]) == (3, 3, 2)
    assert str(r["la"]) == "2025-11-20" and str(r["fa"]) == "2025-11-01"
    assert r["ind"] is True  # MARA.MATKL is in the dictionary


def test_small_group_is_folded(monkeypatch):
    cdhdr = [w.hdr("MATERIAL", "1", "C1", "ALICE", "20251101", "MM02", "U"), w.hdr("MATERIAL", "2", "C2", "BOB", "20251102", "MM02", "U")]
    cdpos = [w.pos("MATERIAL", "1", "C1", "MARA", "MATKL", "U"), w.pos("MATERIAL", "2", "C2", "MARA", "MATKL", "U")]
    _, rows = _build(monkeypatch, cdhdr, cdpos, USERS[:2], min_users=3)
    assert [r["role"] for r in rows] == ["(small group)"] and rows[0]["us"] == 2


def test_unknown_group_without_usr02_and_prefixed_columns(monkeypatch):
    cdhdr = [w.hdr("MATERIAL", "1", "C1", "ALICE", "20251101", "MM02", "U")]
    cdpos = [w.pos("MATERIAL", "1", "C1", "MARA", "MATKL", "U")]
    _, rows = _build(monkeypatch, cdhdr, cdpos, None, prefixed=True)
    assert [r["role"] for r in rows] == ["(unknown)"]


def test_not_read_is_skipped(monkeypatch):
    ev = w.Evidence(monkeypatch, [], [])
    ev.views.pop("CDPOS")
    out = field_actions.build(ev.con, w.FakeSession(), dict(w.RUN))
    assert out["status"] == "skipped"


def test_resolve_l5_by_tcode_and_table():
    a = w.l5("P2P-A", "MM02", ["MARA.MATKL"], order=2)
    b = w.l5("P2P-B", "MM02", ["MARA.BISMT"], ["MARA"], order=1)
    other = w.l5("P2P-C", "ME21N", ["EKKO.LIFNR"])
    doc = w.model(w.l4("P2P-L4A", "MM02", a, b), w.l4("P2P-L4B", "ME21N", other), w.l4("P2P-L4C", "VA01"))
    assert field_actions.resolve_l5(doc, "MM02", "MARA") == ("P2P-B", "P2P-L4A")  # first by order
    assert field_actions.resolve_l5(doc, "MM02", "MARC") == (None, "P2P-L4A")  # the L4 runs that transaction
    assert field_actions.resolve_l5(doc, "VA01", "VBAK") == (None, "P2P-L4C")
    assert field_actions.resolve_l5(doc, "SE16", "MARA") == (None, None)  # outside the modelled process
    assert field_actions.resolve_l5(doc, "", "MARA") == (None, None)


def test_l5_is_stored_with_the_row(monkeypatch):
    doc = w.model(w.l4("P2P-L4A", "MM02", w.l5("P2P-A", "MM02", ["MARA.MATKL"])))
    cdhdr = [w.hdr("MATERIAL", "1", "C1", "ALICE", "20251101", "MM02", "U"), w.hdr("MATERIAL", "2", "C2", "ALICE", "20251101", "SE16", "U")]
    cdpos = [w.pos("MATERIAL", "1", "C1", "MARA", "MATKL", "U"), w.pos("MATERIAL", "2", "C2", "MARA", "MATKL", "U")]
    out, rows = _build(monkeypatch, cdhdr, cdpos, USERS, doc)
    by = {r["tc"]: (r["l5"], r["l4"]) for r in rows}
    assert by == {"MM02": ("P2P-A", "P2P-L4A"), "SE16": (None, None)} and out["outside_model"] == 1


def test_no_user_name_leaves_the_build(monkeypatch):
    cdhdr = [w.hdr("MATERIAL", "1", "C1", "ZZ_SECRET_USER", "20251101", "MM02", "U")]
    cdpos = [w.pos("MATERIAL", "1", "C1", "MARA", "MATKL", "U")]
    out, rows = _build(monkeypatch, cdhdr, cdpos, [{"BNAME": "ZZ_SECRET_USER", "USTYP": "A", "CLASS": "BUYERS"}])
    assert "ZZ_SECRET_USER" not in repr(rows) + repr(out)
