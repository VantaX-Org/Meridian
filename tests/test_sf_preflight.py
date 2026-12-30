"""SF pre-flight: each SF answer to $count maps to its own status (COE0020 not permitted, COE0025 feature off,
COE0018 and "Results List Not Supported" key-read only, 404 not in system), the permission checklist groups the
refused sets by module tag, and the extract keeps the COE code instead of calling every 400 not_permitted.
A synthetic $metadata and a mocked HTTP transport; no system is contacted."""
import json

import httpx

from api.services.connectivity_manager import ConnectivityManager
from sap import successfactors as sfmod
from sap.base import CloudConnectionParams
from sap.sf_preflight import checklist, checklist_csv, checklist_markdown, classify, coe_code, preflight, summary
from sap.successfactors import SuccessFactorsConnector

BASE = "https://api.example.test"


def _set(name, tag=None):
    tags = f"<Documentation><sap:tagcollection><sap:tag>{tag}</sap:tag></sap:tagcollection></Documentation>" \
        if tag else ""
    return f'<EntitySet Name="{name}" EntityType="T.Plain">{tags}</EntitySet>'


SETS = {"Counted": "Area A", "Empty": "Area A", "NoCount": None, "Refused": "Recruiting", "Refused2": None,
        "Off": "Area B", "NoList": None, "Gone": None, "Broken": None}
EDMX = ('<?xml version="1.0"?><edmx:Edmx xmlns:edmx="http://schemas.microsoft.com/ado/2007/06/edmx">'
        '<edmx:DataServices><Schema Namespace="T" xmlns="http://schemas.microsoft.com/ado/2008/09/edm" '
        'xmlns:sap="http://www.successfactors.com/edm/sap">'
        '<EntityType Name="Plain"><Key><PropertyRef Name="id"/></Key><Property Name="id" Type="Edm.String"/>'
        '</EntityType><EntityContainer Name="C">'
        + "".join(_set(n, t) for n, t in SETS.items())
        + _set("KeyOnly", "Results List Not Supported")
        + "</EntityContainer></Schema></edmx:DataServices></edmx:Edmx>")


# as SF answers: a generic "code" and the specific numbered code inside the message
GENERIC = {"COE0020": "COE_GENERAL_FORBIDDEN", "COE0025": "COE_UNSUPPORTED_FEATURE", "COE0018": "COE_GENERAL_BAD_REQUEST"}


def _err(status, code, msg="refused"):
    return httpx.Response(status, json={"error": {"code": GENERIC.get(code, code),
                                                  "message": {"lang": "en-US", "value": f"[{code}]{msg}"}}})


ANSWERS = {
    "Counted": httpx.Response(200, text="42"), "Empty": httpx.Response(200, text="0"),
    "NoCount": httpx.Response(200, text="-1"),
    "Refused": _err(403, "COE0020", "Refused OData entity permission is not enabled"), "Refused2": _err(400, "COE0020", "No permission"),
    "Off": _err(400, "COE0025", "Unsupported feature"), "NoList": _err(400, "COE0018", "results list"),
    "Gone": httpx.Response(404, text="not found"), "Broken": _err(500, "COE_PROPERTY_NOT_FOUND", "x"),
}


def _connector(seen):
    def handler(req):
        seen.append(req.url.path)
        name = req.url.path.split("/")[3]
        if req.url.path.endswith("/$count"):
            return ANSWERS[name]
        return httpx.Response(200, json={"d": {"results": [{"id": "1"}]}})  # $top=1 on NoCount
    c = SuccessFactorsConnector()
    c._params = CloudConnectionParams(base_url=BASE, company_id="co", auth_type="basic", password="not-real")
    c._client = httpx.Client(base_url=BASE, transport=httpx.MockTransport(handler))
    return c


def test_each_sf_answer_has_its_own_status(monkeypatch):
    monkeypatch.setattr(sfmod.time, "sleep", lambda s: None)
    seen = []
    res = {r["set"]: r for r in preflight(_connector(seen), EDMX, workers=3)}
    assert res["Counted"] == {"set": "Counted", "status": "ok", "count": 42, "has_data": True,
                                   "tags": ["Area A"]}
    assert (res["Empty"]["count"], res["Empty"]["has_data"]) == (0, False)
    assert res["NoCount"]["status"] == "ok" and res["NoCount"]["count"] is None and res["NoCount"]["has_data"]
    assert (res["Refused"]["status"], res["Refused"]["coe"], res["Refused"]["http"]) == ("not_permitted", "COE0020", 403)
    assert res["Refused2"]["status"] == "not_permitted"
    assert res["NoList"]["status"] == "key_read_only"
    assert res["Gone"]["status"] == "not_in_system"
    assert (res["Broken"]["status"], res["Broken"]["coe"]) == ("source_error", "COE_PROPERTY_NOT_FOUND")
    # tagged key-only: listed, never requested
    assert res["KeyOnly"] == {"set": "KeyOnly", "status": "key_read_only", "tags": []}
    assert not any("/KeyOnly" in p for p in seen)
    assert summary(list(res.values())) == {
        "sets": 10, "ok": 3, "not_permitted": 2, "feature_off": 1, "key_read_only": 2, "not_in_system": 1,
        "source_error": 1, "excluded": 0, "counted": 2, "with_data": 2}


def test_400_with_coe0025_is_feature_off_not_permitted(monkeypatch):
    monkeypatch.setattr(sfmod.time, "sleep", lambda s: None)
    res = {r["set"]: r for r in preflight(_connector([]), EDMX)}
    assert (res["Off"]["status"], res["Off"]["coe"], res["Off"]["http"]) == ("feature_off", "COE0025", 400)
    assert classify(400, None) == "source_error"  # a bare 400 is no permission verdict
    assert coe_code("SuccessFactors request failed: [COE0025]Unsupported feature :: Client error") == "COE0025"
    # the raw body: SF's generic JSON code comes first, the numbered one in the message decides
    assert coe_code(_err(400, "COE0025").text) == "COE0025"
    assert coe_code('{"error": {"code": "COE_UNSUPPORTED_FEATURE",\n "message": {"value": "[COE0025]x"\n}}}') == "COE0025"


def test_checklist_groups_refused_sets_by_module_tag(monkeypatch):
    monkeypatch.setattr(sfmod.time, "sleep", lambda s: None)
    res = preflight(_connector([]), EDMX)
    assert checklist(res) == [{"area": "(no module tag)", "sets": ["Refused2"]},
                              {"area": "Recruiting", "sets": ["Refused"]}]
    assert checklist_csv(res).splitlines() == [
        "area,entity_set,coe,sf_message", "(no module tag),Refused2,COE0020,No permission",
        "Recruiting,Refused,COE0020,Refused OData entity permission is not enabled"]
    md = checklist_markdown(res)
    assert "## Recruiting" in md and "- [ ] Refused: Refused OData entity permission is not enabled" in md and "COE0025" in md and "- Off" in md


def test_retry_after_is_respected_on_429(monkeypatch):
    waits, calls = [], []
    monkeypatch.setattr(sfmod.time, "sleep", waits.append)

    def handler(req):
        calls.append(1)
        return httpx.Response(429, headers={"Retry-After": "7"}) if len(calls) == 1 else httpx.Response(200, text="5")
    c = SuccessFactorsConnector()
    c._params = CloudConnectionParams(base_url=BASE, company_id="co", auth_type="basic", password="not-real")
    c._client = httpx.Client(base_url=BASE, transport=httpx.MockTransport(handler))
    assert c.count("X") == 5 and waits == [7.0]


class _Conn:
    """Counts and reads by the ANSWERS table, through the real connector."""

    def __init__(self):
        self.seen: list[str] = []
        self.sf = _connector(self.seen)

    def metadata(self, entity=None):
        return EDMX

    def count(self, ent):
        return self.sf.count(ent)

    def read_entity_set(self, ent, **kw):
        return self.sf.read_entity_set(ent, **kw)

    def iter_entity_set(self, ent, **kw):
        if ent == "Broken":  # a source_error in the pre-flight is read again; this read is refused with a code
            raise sfmod.SAPConnectorError("SuccessFactors request failed: [COE0025]Unsupported feature")
        return self.sf.iter_entity_set(ent, **kw)


def test_extract_keeps_coe_and_skips_what_preflight_refused(monkeypatch):
    monkeypatch.setattr(sfmod.time, "sleep", lambda s: None)
    conn = _Conn()
    mgr = ConnectivityManager.__new__(ConnectivityManager)
    mgr._sf_edmx = None
    mgr._sf_preflight(conn, workers=2)
    conn.seen.clear()
    out = {c["table"]: c for c in mgr._sf_every_entity_set(conn, set(), {})}
    assert (out["Off"]["status"], out["Off"]["coe"]) == ("feature_off", "COE0025")
    assert (out["Refused"]["status"], out["Refused"]["coe"]) == ("not_permitted", "COE0020")
    assert out["KeyOnly"]["status"] == "key_read_only" and out["Gone"]["status"] == "not_in_system"
    assert out["Counted"]["status"] == "live"
    assert (out["Broken"]["status"], out["Broken"]["coe"]) == ("feature_off", "COE0025")  # not "not_permitted"
    # refused sets are not requested again by the extract
    assert not any(p.split("/")[3] in ("Off", "Refused", "KeyOnly", "Gone", "NoList") for p in conn.seen)
    json.dumps(mgr.sf_preflight)  # stored with the version as JSON
