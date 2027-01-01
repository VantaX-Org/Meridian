"""Target rules of an ABAP destination from its DDIC (sap/ddic_target_rules.py): one synthetic fixture per family,
the live overlay winning over the bundle, curated rules winning, the Cockpit staging family and the shared dry run.
Every table, field and value here is synthetic, except the ECC 6 bundle table read through the overlay test."""
from sap import ddic_target_rules as dtr
from sap.ddic import Dictionary, get_dictionary
from sap.sf_target_rules import dry_run, summary

LIVE = {"ZTGT": {"table": "ZTGT", "fields": [
    {"name": "MANDT", "key": True, "type": "CLNT", "length": 3},
    {"name": "ZKEY", "key": True, "type": "CHAR", "length": 4, "conversion_exit": "ALPHA"},
    {"name": "ZNUM", "key": False, "type": "NUMC", "length": 3},
    {"name": "ZDAT", "key": False, "type": "DATS", "length": 8},
    {"name": "ZAMT", "key": False, "type": "CURR", "length": 5, "decimals": 2},
    {"name": "ZFLG", "key": False, "type": "CHAR", "length": 1, "domain": "ZDFLG", "has_fixed_values": True},
    {"name": "ZRNG", "key": False, "type": "CHAR", "length": 2, "domain": "ZDRNG", "has_fixed_values": True},
    {"name": "ZREF", "key": False, "type": "CHAR", "length": 3, "check_table": "ZCHK"},
    {"name": "ZLNG", "key": False, "type": "LANG", "length": 1, "conversion_exit": "ISOLA", "check_table": "ZCHK"}],
    "foreign_keys": [{"field": "ZREF", "foreign_table": "ZCHK", "foreign_field": "ZCODE"}]}}
DOMAINS = {"ZDFLG": {"fixed_values": [{"low": "A"}, {"low": "B"}]},
           "ZDRNG": {"fixed_values": [{"low": "01", "high": "09"}]}}


def _dict() -> Dictionary:
    return Dictionary("ecc6").overlay(LIVE, DOMAINS)


def _by(got: dict) -> dict:
    return {(r["family"], r["field"]): r for r in got["rules"]}


def test_every_family_from_the_dictionary():
    got = dtr.generate(_dict(), {"ZTGT": "zmod"}, curated={})
    by = _by(got)
    assert ("required", "ZTGT.ZKEY") in by and ("required", "ZTGT.MANDT") not in by  # the client is never judged
    assert by[("max_length", "ZTGT.ZKEY")]["pattern"] == r"^[\s\S]{0,4}\Z"
    assert by[("type", "ZTGT.ZNUM")]["pattern"] == r"^\d{0,3}\Z"
    assert ("type", "ZTGT.ZDAT") in by and ("type", "ZTGT.ZAMT") in by
    assert by[("fixed_value", "ZTGT.ZFLG")]["allowed_values"] == ["A", "B"]
    assert by[("check_table", "ZTGT.ZREF")]["reference_set"] == "ZCHK.ZCODE"
    assert by[("key_unique", "ZTGT.ZKEY")]["fields"] == ["ZTGT.ZKEY"]
    # an interval domain and a conversion exit with another external form are gaps, not rules
    assert ("fixed_value", "ZTGT.ZRNG") not in by and not any(f == "ZTGT.ZLNG" for _, f in by)
    assert any("ZDRNG has an interval" in g for g in got["gaps"]) and any("ISOLA" in g for g in got["gaps"])
    s = summary(got)
    assert s["by_module"] == {"zmod": s["rules"]} and s["by_family"]["check_table"] == 1
    assert all(r["rule_authority"] == "target_ddic" and r["generated"] for r in got["rules"])


def test_curated_rule_wins_on_the_same_field_and_check():
    cur = {("ZTGT.ZREF", "referential_check"): {"id": "AP-1", "severity": "critical", "message": "curated text"},
           ("ZTGT.ZNUM", "regex_check"): {"id": "AP-2", "severity": "low", "message": "a format of its own"}}
    by = _by(dtr.generate(_dict(), {"ZTGT": "zmod"}, curated=cur))
    r = by[("check_table", "ZTGT.ZREF")]
    assert (r["severity"], r["message"], r["curated"]) == ("critical", "curated text", "AP-1")
    assert "curated" not in by[("type", "ZTGT.ZNUM")]  # a curated regex is not the DDIC type


def test_dry_run_fails_each_family_and_passes_a_clean_record():
    got = dtr.generate(_dict(), {"ZTGT": "zmod"}, curated={})
    values = dtr.values_from_config({"ZCHK": [{"ZCODE": "R1"}, {"ZCODE": "R2"}]}, got["rules"])
    clean = {"ZKEY": "0001", "ZNUM": "007", "ZDAT": "20270101", "ZAMT": "123.45", "ZFLG": "A", "ZREF": "R1"}
    bad = {"ZKEY": "00002", "ZNUM": "7a", "ZDAT": "2027-01-01", "ZAMT": "1234.5", "ZFLG": "C", "ZREF": "R9"}
    blank = {**clean, "ZKEY": ""}
    out = dry_run(None, got["rules"], {"ZTGT": [("clean", clean), ("bad", bad), ("blank", blank), ("dup", clean)]},
                  values)
    recs = out["records"]["ZTGT"]
    assert "clean" not in recs or {f["family"] for f in recs["clean"]} == {"key_unique"}
    assert {f["family"] for f in recs["bad"]} == {"max_length", "type", "fixed_value", "check_table"}
    assert {f["family"] for f in recs["blank"]} == {"required"}
    assert {f["family"] for f in recs["dup"]} == {"key_unique"}
    assert not out["not_run"]


def test_check_table_not_read_is_not_run():
    got = dtr.generate(_dict(), {"ZTGT": "zmod"}, curated={})
    out = dry_run(None, got["rules"], {"ZTGT": [("r", {"ZKEY": "1", "ZREF": "R1"})]}, dtr.values_from_config({}, got["rules"]))
    assert out["not_run"] == {"DDT-CHK-ZTGT-ZREF": "ZCHK.ZCODE not read from the destination"}


def test_cockpit_staging_keys_and_project_mandatory_fields():
    staging = {"/1LT/DSZZZ000001": [{"name": "MANDT", "key": True, "type": "CLNT", "length": 3},
                                    {"name": "ZOBJ", "key": True, "type": "CHAR", "length": 10},
                                    {"name": "ZTXT", "key": False, "type": "CHAR", "length": 5}]}
    got = dtr.generate(Dictionary("ecc6"), {}, staging, {"cockpit_mandatory": {"/1LT/DSZZZ000001": ["ztxt", "ZNOPE"],
                                                                                "/1LT/DSGONE": ["X"]}}, curated={})
    req = sorted(r["field"] for r in got["rules"] if r["family"] == "cockpit_required")
    assert req == ["/1LT/DSZZZ000001.ZOBJ", "/1LT/DSZZZ000001.ZTXT"]
    assert {r["module"] for r in got["rules"]} == {dtr.COCKPIT_MODULE}
    assert "cockpit_mandatory /1LT/DSZZZ000001.ZNOPE: not a field of the staging table" in got["gaps"]
    assert "cockpit_mandatory /1LT/DSGONE: no such staging table was read" in got["gaps"]
    without = dtr.generate(Dictionary("ecc6"), {}, staging, {}, curated={})
    assert any("KBA 2700145" in g for g in without["gaps"])


def test_live_overlay_wins_over_the_bundle():
    bundle = get_dictionary("ecc6")
    base = _by(dtr.generate(bundle, {"LFA1": "accounts_payable"}, curated={}))
    assert base[("max_length", "LFA1.LAND1")]["pattern"] == r"^[\s\S]{0,3}\Z"
    assert base[("check_table", "LFA1.LAND1")]["reference_set"] == "T005.LAND1"
    live_fields = [{"name": f.name, "key": f.key, "type": f.type, "length": f.length, "decimals": f.decimals,
                    "domain": f.domain, "check_table": f.check_table, "conversion_exit": f.conversion_exit}
                   for f in bundle.table("LFA1").fields.values()]
    live_fields = [{**f, "length": 5} if f["name"] == "LAND1" else f for f in live_fields]
    live_fields.append({"name": "ZZSYN", "key": False, "type": "CHAR", "length": 2})
    live = bundle.overlay({"LFA1": {"table": "LFA1", "fields": live_fields,
                                    "foreign_keys": [{"field": "LAND1", "foreign_table": "T005",
                                                      "foreign_field": "LAND1"}]}})
    by = _by(dtr.generate(live, {"LFA1": "accounts_payable"}, curated={}))
    assert by[("max_length", "LFA1.LAND1")]["pattern"] == r"^[\s\S]{0,5}\Z"
    assert ("max_length", "LFA1.ZZSYN") in by


def test_is_abap():
    assert dtr.is_abap("ecc") and dtr.is_abap("s4hana_onprem") and dtr.is_abap("ewm")
    assert not dtr.is_abap("successfactors") and not dtr.is_abap(None)


class _Result(list):
    def first(self):
        return self[0] if self else None

    def fetchall(self):
        return list(self)


class _Db:
    """Answers the target-rules routes' statements for an ABAP destination; rows written are kept."""

    def __init__(self):
        self.stored: list[dict] = []
        self.committed = False

    async def run_sync(self, fn):
        return fn(None)

    async def execute(self, stmt, params=None):
        sql = str(stmt)
        if "system_type FROM sap_systems" in sql:
            return _Result([("ecc",)])
        if sql.startswith("SELECT 1 FROM sap_systems"):
            return _Result([(1,)])
        if sql.startswith("INSERT INTO sf_target_rules"):
            self.stored.append(params)
        if sql.startswith("SELECT set_name, rules"):
            return _Result([(p["n"], p["r"], p["h"], p["p"], p["g"], None) for p in self.stored])
        return _Result()

    async def commit(self):
        self.committed = True


def test_routes_generate_store_and_dry_run_an_abap_destination(monkeypatch):
    import asyncio
    import uuid

    from api.deps import Tenant
    from api.routes import sf_target_rules as route
    from api.services import source_design

    async def _audit(*_a, **_k):
        return None
    monkeypatch.setattr(route, "write_audit", _audit)
    monkeypatch.setattr(source_design, "dictionary_for", lambda s, sid, st: _dict())
    monkeypatch.setattr(source_design, "latest_snapshot_id", lambda s, sid: "snap-1")
    monkeypatch.setattr(dtr, "scope", lambda d, st: {"ZTGT": "zmod"})
    monkeypatch.setattr(dtr, "config_rows", lambda s, sid: {"ZCHK": [{"ZCODE": "R1"}]})
    db, tenant, sid = _Db(), Tenant(uuid.uuid4(), "T", []), str(uuid.uuid4())
    body = route.TargetRulesBody(staging={"/1LT/DSZZZ000001": [route.StagingField(name="ZOBJ", key=True,
                                                                                   type="CHAR", length=3)]})
    out = asyncio.run(route.generate_target_rules(sid, body, None, db, tenant, "admin"))
    assert out["metadata_hash"] == "ddic:snap-1" and db.committed
    assert out["summary"]["by_module"].keys() == {"zmod", dtr.COCKPIT_MODULE}
    assert {p["n"] for p in db.stored} == {"ZTGT", "/1LT/DSZZZ000001"}
    recs = route.DryRunBody(records={"ZTGT": [{"ZKEY": "1", "ZREF": "R9"}]})
    got = asyncio.run(route.dry_run_target_rules(sid, recs, db, tenant, "admin"))
    assert [f["family"] for f in got["records"]["ZTGT"]["ZKEY=1"]] == ["check_table"]
    assert "stale" not in got
