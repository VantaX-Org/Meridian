"""SF delta reads (slice 8) through the real connector against a mocked server: a set with a last-change stamp is read
``stamp gt <watermark>`` and merged by key over the baseline (an updated row, a new row, a new history row), a key the
delta does not return is kept (SF returns no deleted rows), a set without a stamp is read in full and marked hash, a
refused filter and a missing baseline copy fall back to a full read, and the watermark is the greatest stamp less the
overlap. Synthetic names and rows only; no system is contacted."""
from __future__ import annotations

from datetime import datetime

import httpx
import pandas as pd

from api.services import delta_extraction as dx
from api.services.connectivity_manager import ConnectivityManager, DeltaRequest
from sap.base import CloudConnectionParams
from sap.successfactors import SuccessFactorsConnector, catalogue

BASE = "https://api.successfactors.eu"


def _type(name, keys, props):
    refs = "".join(f'<PropertyRef Name="{k}"/>' for k in keys)
    body = "".join(f'<Property Name="{n}" Type="{t}" {extra}/>' for n, t, extra in props)
    return f'<EntityType Name="{name}"><Key>{refs}</Key>{body}</EntityType>'


S, DT, DTO = "Edm.String", "Edm.DateTime", "Edm.DateTimeOffset"
TYPES = {
    "Thing": (["id"], [("id", S, ""), ("name", S, ""), ("lastModifiedDateTime", DTO, "")]),
    "Hist": (["code", "effectiveStartDate"], [("code", S, ""), ("effectiveStartDate", DT, ""),
                                              ("effectiveEndDate", DT, ""), ("lastModifiedOn", DT, "")]),
    "NoStamp": (["id"], [("id", S, ""), ("name", S, "")]),
    "Refuses": (["id"], [("id", S, ""), ("lastModified", DT, "")]),
    "NoBase": (["id"], [("id", S, ""), ("lastModifiedDateTime", DTO, "")]),
    "Unfilterable": (["id"], [("id", S, ""), ("lastModifiedDateTime", DTO, 'sap:filterable="false"')]),
}
EDMX = ('<edmx:Edmx xmlns:edmx="http://schemas.microsoft.com/ado/2007/06/edmx" '
        'xmlns:sap="http://www.sap.com/Protocols/SAPData"><Schema>'
        + "".join(_type(n, *v) for n, v in TYPES.items())
        + "<EntityContainer>" + "".join(f'<EntitySet Name="{n}" EntityType="S.{n}"/>' for n in TYPES)
        + "</EntityContainer></Schema></edmx:Edmx>")


def ms(iso: str) -> str:
    return f"/Date({int(datetime.fromisoformat(iso + '+00:00').timestamp() * 1000)})/"


class Server:
    """Answers full reads from ``full`` and filtered reads from ``changed``; records every query."""

    def __init__(self):
        self.queries: list[tuple[str, dict]] = []
        self.full = {
            "Thing": [{"id": "a1", "name": "one", "lastModifiedDateTime": ms("2026-01-01T10:00:00")},
                      {"id": "a2", "name": "two", "lastModifiedDateTime": ms("2026-01-02T10:00:00")},
                      {"id": "a9", "name": "nine", "lastModifiedDateTime": ms("2026-01-01T09:00:00")}],
            "Hist": [{"code": "H", "effectiveStartDate": ms("2020-01-01T00:00:00"), "effectiveEndDate": "x",
                      "lastModifiedOn": ms("2026-01-03T08:00:00")}],
            "NoStamp": [{"id": "n1", "name": "x"}],
            "Refuses": [{"id": "r1", "lastModified": ms("2026-01-01T00:00:00")}],
            "NoBase": [{"id": "b1", "lastModifiedDateTime": ms("2026-01-01T00:00:00")}],
            "Unfilterable": [{"id": "u1", "lastModifiedDateTime": ms("2026-01-01T00:00:00")}],
        }
        self.changed = {
            # a2 changed, a3 new; a9 deleted in SF but a delta never says so
            "Thing": [{"id": "a2", "name": "TWO", "lastModifiedDateTime": ms("2026-02-01T12:00:00")},
                      {"id": "a3", "name": "three", "lastModifiedDateTime": ms("2026-02-01T11:00:00")}],
            "Hist": [{"code": "H", "effectiveStartDate": ms("2026-02-01T00:00:00"), "effectiveEndDate": "y",
                      "lastModifiedOn": ms("2026-02-01T09:00:00")}],
        }

    def __call__(self, req: httpx.Request) -> httpx.Response:
        ent = req.url.path.split("/")[3]
        q = dict(req.url.params)
        self.queries.append((ent, q))
        flt = q.get("$filter")
        if flt and ent == "Refuses":
            return httpx.Response(400, json={"error": {"message": {"value": "[COE0021]Invalid filter"}}})
        if "fromDate" in q and ent not in ("Hist",):
            return httpx.Response(400, json={"error": {"message": {"value": "[COE0002]fromDate not supported"}}})
        rows = self.changed.get(ent, []) if flt else self.full[ent]
        return httpx.Response(200, json={"d": {"results": [dict(r) for r in rows]}})


class Conn:
    def __init__(self, server):
        self.sf = SuccessFactorsConnector()
        self.sf._params = CloudConnectionParams(base_url=BASE, company_id="co", auth_type="basic", password="not-real")
        self.sf._client = httpx.Client(base_url=BASE, transport=httpx.MockTransport(server))

    def metadata(self, entity=None):
        return EDMX

    def read_entity_set(self, ent, **kw):
        return self.sf.read_entity_set(ent, **kw)

    def iter_entity_set(self, ent, **kw):
        return self.sf.iter_entity_set(ent, **kw)


def _manager():
    mgr = ConnectivityManager.__new__(ConnectivityManager)
    mgr._sf_edmx = None
    mgr.sf_preflight = [{"set": n, "status": "ok", "count": len(r)} for n, r in Server().full.items()]
    return mgr


def _run(server, delta=None):
    stored: dict[str, pd.DataFrame] = {}
    out = {c["table"]: c for c in _manager()._sf_every_entity_set(
        Conn(server), set(), {}, sink=lambda t, pages, e: stored.__setitem__(t, pd.concat([pd.DataFrame(), *pages])),
        workers=2, delta=delta)}
    return out, stored


def _loader(stored: dict[str, pd.DataFrame], missing=()):
    """run_extraction.baseline_loader's contract over frames in memory: plain names, strings, blanks for nulls."""
    def load(table, columns):
        if table in missing or table not in stored:
            return None
        df = stored[table].astype("string").fillna("")
        return df.rename(columns=lambda c: c.split(".", 1)[-1])
    return load


def test_catalogue_names_the_filterable_stamp_only():
    sets = catalogue(EDMX)["sets"]
    assert sets["Thing"]["last_modified"] == ["lastModifiedDateTime", DTO]
    assert sets["Hist"]["last_modified"] == ["lastModifiedOn", DT]
    assert sets["Refuses"]["last_modified"] == ["lastModified", DT]
    assert sets["NoStamp"]["last_modified"] is None and sets["Unfilterable"]["last_modified"] is None


def test_filter_literal_and_watermark():
    assert dx.sf_since_filter("lastModifiedDateTime", DTO, "2026-01-02T09:50:00") == \
        "lastModifiedDateTime gt datetimeoffset'2026-01-02T09:50:00Z'"
    assert dx.sf_since_filter("lastModifiedOn", DT, "2026-01-02T09:50:00") == \
        "lastModifiedOn gt datetime'2026-01-02T09:50:00'"
    now = datetime(2026, 6, 1)
    assert dx.sf_watermark("2026-01-02T10:00:00", now) == "2026-01-02T09:50:00"
    assert dx.sf_watermark("2026-01-02", now) == "2026-01-01T23:50:00"
    assert dx.sf_watermark("9999-12-31T00:00:00", now) == "2026-05-31T23:50:00", "a future stamp is capped at now"
    assert dx.sf_watermark(None, now) is None
    assert dx.sf_watermarks([{"table": "A", "status": "live", "watermark": "w"},
                             {"table": "B", "status": "failed", "watermark": "w"}, {"table": "C"}]) == {"A": "w"}


def test_full_then_delta_merges_changes_and_keeps_keys_sf_does_not_report_deleted():
    server = Server()
    full, base = _run(server)
    assert full["Thing"]["watermark"] == "2026-01-02T09:50:00" and full["Thing"]["complete"]
    assert full["Hist"]["watermark"] == "2026-01-03T07:50:00"
    assert "watermark" not in full["NoStamp"] and "delta" not in full["Thing"]

    server.queries.clear()
    req = DeltaRequest("20260102", _loader(base, missing={"NoBase"}), watermarks=dx.sf_watermarks(full.values()))
    out, stored = _run(server, req)
    q = {e: p for e, p in server.queries if "$filter" in p}

    # Thing: changed rows only, merged by key; a9 (gone in SF) is kept, never inferred deleted
    assert q["Thing"]["$filter"] == "lastModifiedDateTime gt datetimeoffset'2026-01-02T09:50:00Z'"
    t = out["Thing"]
    assert t["delta"]["mode"] == "last_modified" and t["delta"]["reread"] == 2 and t["complete"]
    assert t["rows"] == 4 and t["watermark"] == "2026-02-01T11:50:00"
    names = dict(zip(stored["Thing"]["Thing.id"], stored["Thing"]["Thing.name"]))
    assert names == {"a1": "one", "a9": "nine", "a2": "TWO", "a3": "three"}

    # Hist: effective dated, so every record since 1900 is asked for; the new history row is added
    assert q["Hist"]["fromDate"] == "1900-01-01" and q["Hist"]["$filter"].startswith("lastModifiedOn gt datetime'")
    assert out["Hist"]["rows"] == 2 and out["Hist"]["delta"]["reread"] == 1

    # no stamp, a refused filter, an unfilterable stamp, no baseline copy: read in full, compared by hash
    assert out["NoStamp"]["delta"] == {"mode": "hash", "reason": "no last-modified property"}
    assert out["Unfilterable"]["delta"]["mode"] == "hash"
    assert out["Refuses"]["delta"] == {"mode": "hash", "reason": "SF refused the last-modified filter"}
    assert out["Refuses"]["rows"] == 1 and out["Refuses"]["complete"]
    assert out["NoBase"]["delta"]["reason"] == "the baseline holds no copy of the set" and out["NoBase"]["rows"] == 1
    assert "NoBase" not in q


def test_a_delta_that_reads_nothing_keeps_its_watermark():
    server = Server()
    full, base = _run(server)
    server.changed = {}
    req = DeltaRequest("20260102", _loader(base), watermarks=dx.sf_watermarks(full.values()))
    out, stored = _run(server, req)
    assert out["Thing"]["delta"]["reread"] == 0 and out["Thing"]["rows"] == 3
    assert out["Thing"]["watermark"] == full["Thing"]["watermark"]
    assert len(stored["Thing"]) == 3


def test_a_set_without_a_baseline_watermark_is_read_in_full():
    server = Server()
    _, base = _run(server)
    out, _ = _run(server, DeltaRequest("20260102", _loader(base), watermarks={}))
    assert out["Thing"]["delta"] == {"mode": "hash", "reason": "no watermark in the baseline"}
    assert out["Thing"]["rows"] == 3


def test_track_table_maps_sf_modes_onto_the_logged_ones():
    from unittest.mock import MagicMock
    df = pd.DataFrame({"T.id": ["1", "2"]})
    for info, mode, read in (({"mode": "last_modified", "reread": 1}, "change_date", 1), ({"mode": "hash"}, "full", 2)):
        change, _ = dx.track_table(MagicMock(), "t", "v", "m", "T", df, ["T.id"], {"delta": info}, False)
        assert (change.mode, change.rows_read, change.rows_total) == (mode, read, 2)
