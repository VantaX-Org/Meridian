"""SF raw sets read in parallel through the real connector against a mocked server: a 429 with Retry-After is
waited out, a set without snapshot paging falls back to server paging, a short read is not complete, a page error
on page 3 stores nothing, an effective-dated set may return more rows than its $count, empty and staged sets are
not requested. Synthetic names and rows only; no system is contacted."""
import threading
import time
from email.utils import format_datetime
from datetime import datetime, timedelta, timezone

import httpx
import pandas as pd
import pytest

import sap.successfactors as sfmod
from api.services.connectivity_manager import ConnectivityManager
from sap.base import CloudConnectionParams
from sap.successfactors import SuccessFactorsConnector, backoff, catalogue, entity_keys, entity_model, retry_after

BASE = "https://api.successfactors.eu"
real_sleep = time.sleep


def _type(name, keys, extra=()):
    props = "".join(f'<Property Name="{p}" Type="Edm.String"/>' for p in (*keys, *extra))
    refs = "".join(f'<PropertyRef Name="{k}"/>' for k in keys)
    return f'<EntityType Name="{name}"><Key>{refs}</Key>{props}</EntityType>'


SETS = {"Plain": ["id"], "Dated": ["code", "effectiveStartDate"], "Short": ["id"], "Broken": ["id"],
        "Throttled": ["id"], "NoSnap": ["id"], "Staged": ["id"], "Empty": ["id"], "DatedEmpty": ["code", "startDate"]}
EDMX = ('<edmx:Edmx xmlns:edmx="http://schemas.microsoft.com/ado/2007/06/edmx"><Schema>'
        + "".join(_type(n, k) for n, k in SETS.items())
        + "<EntityContainer>" + "".join(f'<EntitySet Name="{n}" EntityType="S.{n}"/>' for n in SETS)
        + "</EntityContainer></Schema></edmx:Edmx>")
COUNTS = {"Plain": 3, "Dated": 2, "Short": 5, "Broken": 9, "Throttled": 1, "NoSnap": 1, "Staged": 7, "Empty": 0,
          "DatedEmpty": 0}


class Server:
    def __init__(self):
        self.lock = threading.Lock()
        self.active = self.most = 0
        self.paths: list[str] = []
        self.throttled = 0

    def rows(self, n, prefix):
        return [{"id": f"{prefix}{i}", "__metadata": {"uri": "u"}} for i in range(n)]

    def page(self, rows, nxt=None):
        d = {"results": rows}
        if nxt:
            d["__next"] = f"{BASE}/odata/v2/{nxt}"
        return httpx.Response(200, json={"d": d})

    def __call__(self, req: httpx.Request) -> httpx.Response:
        with self.lock:
            self.active += 1
            self.most = max(self.most, self.active)
        try:
            real_sleep(0.05)  # long enough for the other readers to be in flight too
            return self.answer(req)
        finally:
            with self.lock:
                self.active -= 1

    def answer(self, req):
        ent = req.url.path.split("/")[3]
        q = req.url.params
        self.paths.append(ent)
        if ent == "Plain":
            return self.page(self.rows(1, "c"), None) if "$skiptoken" in q else self.page(self.rows(2, "a"), "Plain?$skiptoken=t")
        if ent == "DatedEmpty":  # nothing in force today, nothing ever either
            return self.page([])
        if ent == "Dated":  # every effective-dated record: more than today's $count
            return self.page([{"code": "C1", "effectiveStartDate": d} for d in ("2020-01-01", "2021-01-01", "2022-01-01")]
                             + [{"code": "C2", "effectiveStartDate": "2020-01-01"}])
        if "fromDate" in q:  # SF refuses fromDate on a set that is not effective dated
            return httpx.Response(400, json={"error": {"message": {"value": "[COE0002]fromDate not supported"}}})
        if ent == "Short":
            return self.page(self.rows(3, "s"))
        if ent == "Broken":
            tok = q.get("$skiptoken")
            if tok == "p3":
                return httpx.Response(500, text="boom")
            return self.page(self.rows(2, f"b{tok}"), f"Broken?$skiptoken={'p2' if tok is None else 'p3'}")
        if ent == "Throttled":
            with self.lock:
                self.throttled += 1
                first = self.throttled == 1
            return httpx.Response(429, headers={"Retry-After": "3"}) if first else self.page(self.rows(1, "t"))
        if ent == "NoSnap":
            if q.get("paging") == "snapshot":
                return httpx.Response(400, json={"error": {"message": {"value": "[COE0019]snapshot not supported"}}})
            return self.page(self.rows(1, "n"))
        raise AssertionError(f"{ent} must not be requested")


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

    @property
    def paging(self):
        return self.sf.paging


@pytest.fixture
def waits(monkeypatch):
    out: list[float] = []
    monkeypatch.setattr(sfmod.time, "sleep", out.append)
    return out


def test_parallel_read_with_retry_fallback_completeness_and_resume(waits):
    server = Server()
    conn = Conn(server)
    mgr = ConnectivityManager.__new__(ConnectivityManager)
    mgr._sf_edmx = None
    mgr.sf_preflight = [{"set": n, "status": "ok", "count": c} for n, c in COUNTS.items()]
    stored: dict[str, pd.DataFrame] = {}
    staged = {"Staged": {"table": "Staged", "status": "live", "rows": 7, "entity": "Staged", "raw": True}}

    out = {c["table"]: c for c in mgr._sf_every_entity_set(
        conn, set(), {}, sink=lambda t, pages, e: stored.__setitem__(t, pd.concat([pd.DataFrame(), *pages])),
        skip=staged, workers=4)}

    assert server.most > 1  # sets were in flight together
    assert out["Plain"]["rows"] == 3 and out["Plain"]["complete"] and len(stored["Plain"]) == 3
    assert out["Plain"]["paging"] == "snapshot"
    assert out["Dated"]["rows"] == 4 and out["Dated"]["complete"]  # history beyond today's $count
    assert out["Short"]["complete"] is False and "read 3 of the 5" in out["Short"]["detail"]
    assert out["Broken"]["status"] == "source_error" and "Broken" not in stored  # partial read never stored
    assert out["Throttled"]["status"] == "live" and 3.0 in waits  # Retry-After honoured, no failure
    assert out["NoSnap"]["rows"] == 1 and out["NoSnap"]["paging"] == "server"
    assert out["Staged"]["resumed"] and "Staged" not in server.paths  # resume: not read again
    assert out["Empty"]["skipped"] == "empty" and "Empty" not in server.paths
    # dated: a $count of 0 is today's records only, so the set is still read
    assert "DatedEmpty" in server.paths and out["DatedEmpty"]["rows"] == 0 and out["DatedEmpty"]["complete"]
    assert "__metadata" not in "".join(stored["Plain"].columns)


def test_retry_budget_is_bounded_and_auth_is_never_retried(waits):
    calls = []

    def handler(req):
        calls.append(1)
        return httpx.Response(503)
    c = Conn(handler).sf
    with pytest.raises(sfmod.SAPConnectorError, match=r"after 8 attempts"):
        c._request_with_retry("GET", "/odata/v2/X")
    assert len(calls) == sfmod._MAX_RETRIES == 8 and len(waits) == 7
    assert all(w <= sfmod._BACKOFF_CAP_S for w in waits)

    calls.clear()
    c = Conn(lambda req: calls.append(1) or httpx.Response(401)).sf
    with pytest.raises(sfmod.SAPConnectorError, match="refused the sign-in"):
        c._request_with_retry("GET", "/odata/v2/X")
    assert len(calls) == 1


def test_timeout_is_retried(waits):
    calls = []

    def handler(req):
        calls.append(1)
        if len(calls) < 3:
            raise httpx.ReadTimeout("slow", request=req)
        return httpx.Response(200, text="4")
    assert Conn(handler).sf.count("X") == 4 and len(waits) == 2


def test_backoff_grows_with_jitter_and_retry_after_takes_a_date():
    assert 1.0 <= backoff(1) <= 2.0 and 8.0 <= backoff(4) <= 16.0 and backoff(30) <= 60.0
    when = format_datetime(datetime.now(timezone.utc) + timedelta(seconds=30), usegmt=True)
    assert 25 <= retry_after(httpx.Response(429, headers={"Retry-After": when})) <= 30
    assert retry_after(httpx.Response(429, headers={"Retry-After": "soon"})) is None


def test_metadata_is_parsed_once_for_every_entity():
    catalogue.cache_clear()
    for n in SETS:
        entity_model(EDMX, n)
        entity_keys(EDMX, n)
    assert catalogue.cache_info().misses == 1


def test_a_failed_store_stops_the_queued_reads(waits, tmp_path, monkeypatch):
    import tempfile
    monkeypatch.setattr(tempfile, "tempdir", str(tmp_path))
    server = Server()
    mgr = ConnectivityManager.__new__(ConnectivityManager)
    mgr._sf_edmx = None
    mgr.sf_preflight = []

    def sink(table, pages, entry):
        raise RuntimeError("upload failed")
    with pytest.raises(RuntimeError):
        mgr._sf_every_entity_set(Conn(server), set(), {}, sink=sink, workers=1)
    assert len(set(server.paths)) < len(SETS)  # the queued sets were never requested
    assert not list(tmp_path.iterdir())  # no spool left behind
