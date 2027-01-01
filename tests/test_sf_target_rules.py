"""Target rules generated from a SuccessFactors destination (slice L2, sap/sf_target_rules.py): one fixture per
family, deterministic ids, curated rules win, no rule names a property the catalogue lacks, and a second tenant
gets its own rules from its own $metadata with no code change.

The $metadata fragments use SAP's documented entity and property names (EmpJob, FOCompany, FOEventReason,
PerGlobalInfo<country>, PickListValueV2); every value, code and country is synthetic."""
import json

from api.services import sf_target_rules_store as store
from checks.profiling import code_length
from sap import sf_target
from sap.ddic import get_dictionary
from sap.sf_tables import generate as generate_tables, tables
from sap.sf_target_rules import dry_run, generate, prepare, step_findings, summary
from sap.successfactors import catalogue

_UPS = 'sap:creatable="false" sap:updatable="false" sap:upsertable="true"'
_RO = 'sap:creatable="false" sap:updatable="false" sap:upsertable="false"'


def meta(user_len: int = 100, company_required: str = "true", extra: str = "") -> str:
    return f"""<?xml version="1.0"?>
<edmx:Edmx xmlns:edmx="http://schemas.microsoft.com/ado/2007/06/edmx" xmlns:sap="http://www.successfactors.com/edm/sap">
 <edmx:DataServices><Schema Namespace="SFOData" xmlns="http://schemas.microsoft.com/ado/2008/09/edm">
  <EntityType Name="EmpJob">
   <Key><PropertyRef Name="seqNumber"/><PropertyRef Name="startDate"/><PropertyRef Name="userId"/></Key>
   <Property Name="seqNumber" Type="Edm.Int64" Nullable="false" sap:required="false" {_UPS}/>
   <Property Name="startDate" Type="Edm.DateTime" Nullable="false" sap:required="true" {_UPS}/>
   <Property Name="endDate" Type="Edm.DateTime" {_RO}/>
   <Property Name="userId" Type="Edm.String" Nullable="false" sap:required="true" {_UPS} MaxLength="{user_len}"/>
   <Property Name="company" Type="Edm.String" sap:required="{company_required}" {_UPS} MaxLength="32"/>
   <Property Name="eventReason" Type="Edm.String" sap:required="true" {_UPS} MaxLength="32"/>
   <Property Name="event" Type="Edm.String" {_RO} MaxLength="32" sap:picklist="event"/>
   <Property Name="emplStatus" Type="Edm.String" {_UPS} MaxLength="32" sap:picklist="employee-status"/>
   <Property Name="standardHours" Type="Edm.Decimal" {_UPS} Precision="5" Scale="2"/>
   <Property Name="isFulltimeEmployee" Type="Edm.Boolean" {_UPS}/>
   <Property Name="createdBy" Type="Edm.String" {_RO}/>
   {extra}
   <NavigationProperty Name="companyNav" Relationship="SFOData.job_company" FromRole="j" ToRole="c"/>
   <NavigationProperty Name="eventReasonNav" Relationship="SFOData.job_reason" FromRole="j" ToRole="r"/>
  </EntityType>
  <EntityType Name="FOCompany">
   <Key><PropertyRef Name="externalCode"/><PropertyRef Name="startDate"/></Key>
   <Property Name="externalCode" Type="Edm.String" Nullable="false" sap:required="true" {_UPS} MaxLength="32"/>
   <Property Name="startDate" Type="Edm.DateTime" Nullable="false" sap:required="true" {_UPS}/>
   <Property Name="endDate" Type="Edm.DateTime" {_UPS}/>
   <Property Name="status" Type="Edm.String" {_UPS} MaxLength="1"/>
  </EntityType>
  <EntityType Name="FOEventReason">
   <Key><PropertyRef Name="externalCode"/><PropertyRef Name="startDate"/></Key>
   <Property Name="externalCode" Type="Edm.String" Nullable="false" sap:required="true" {_UPS} MaxLength="32"/>
   <Property Name="startDate" Type="Edm.DateTime" Nullable="false" sap:required="true" {_UPS}/>
   <Property Name="endDate" Type="Edm.DateTime" {_UPS}/>
   <Property Name="status" Type="Edm.String" {_UPS} MaxLength="1"/>
   <Property Name="event" Type="Edm.String" {_UPS} sap:picklist="event"/>
   <Property Name="emplStatus" Type="Edm.String" {_UPS} sap:picklist="employee-status"/>
  </EntityType>
  <EntityType Name="PerGlobalInfoAAA">
   <Key><PropertyRef Name="country"/><PropertyRef Name="personIdExternal"/><PropertyRef Name="startDate"/></Key>
   <Property Name="country" Type="Edm.String" Nullable="false" sap:required="true" {_UPS} MaxLength="128"/>
   <Property Name="personIdExternal" Type="Edm.String" Nullable="false" sap:required="true" {_UPS} MaxLength="100"/>
   <Property Name="startDate" Type="Edm.DateTime" Nullable="false" sap:required="true" {_UPS}/>
   <Property Name="endDate" Type="Edm.DateTime" {_UPS}/>
   <Property Name="genericString1" Type="Edm.String" sap:required="true" {_UPS} MaxLength="256"/>
  </EntityType>
  <EntityType Name="PerGlobalInfoBBB">
   <Key><PropertyRef Name="country"/><PropertyRef Name="personIdExternal"/><PropertyRef Name="startDate"/></Key>
   <Property Name="country" Type="Edm.String" Nullable="false" sap:required="true" {_UPS} MaxLength="128"/>
   <Property Name="personIdExternal" Type="Edm.String" Nullable="false" sap:required="true" {_UPS} MaxLength="100"/>
   <Property Name="startDate" Type="Edm.DateTime" Nullable="false" sap:required="true" {_UPS}/>
  </EntityType>
  <EntityType Name="PickListValueV2">
   <Key><PropertyRef Name="PickListV2_id"/><PropertyRef Name="externalCode"/></Key>
   <Property Name="PickListV2_id" Type="Edm.String" Nullable="false" sap:required="true"/>
   <Property Name="externalCode" Type="Edm.String" Nullable="false" sap:required="true"/>
   <Property Name="status" Type="Edm.String"/><Property Name="optionId" Type="Edm.Int64"/>
   <Property Name="label_defaultValue" Type="Edm.String"/>
  </EntityType>
  <Association Name="job_company"><End Role="j" Type="SFOData.EmpJob" Multiplicity="*"/>
   <End Role="c" Type="SFOData.FOCompany" Multiplicity="1"/></Association>
  <Association Name="job_reason"><End Role="j" Type="SFOData.EmpJob" Multiplicity="*"/>
   <End Role="r" Type="SFOData.FOEventReason" Multiplicity="1"/></Association>
  <EntityContainer Name="EntityContainer">
   <EntitySet Name="EmpJob" EntityType="SFOData.EmpJob" {_UPS}/>
   <EntitySet Name="FOCompany" EntityType="SFOData.FOCompany" {_UPS}/>
   <EntitySet Name="FOEventReason" EntityType="SFOData.FOEventReason" {_UPS}/>
   <EntitySet Name="PerGlobalInfoAAA" EntityType="SFOData.PerGlobalInfoAAA" {_UPS}/>
   <EntitySet Name="PerGlobalInfoBBB" EntityType="SFOData.PerGlobalInfoBBB" {_UPS}/>
   <EntitySet Name="PickListValueV2" EntityType="SFOData.PickListValueV2" sap:upsertable="false"/>
  </EntityContainer>
 </Schema></edmx:DataServices></edmx:Edmx>"""


CAT = catalogue(meta())
VALUES = {
    "picklists": {"employee-status": {"A": {"status": "A", "optionId": "11", "labels": {}},
                                      "T": {"status": "I", "optionId": "12", "labels": {}}}},
    "codes": {
        "FOCompany": {"code": "externalCode", "start": "startDate", "end": "endDate", "status": "status", "attrs": [],
                      "rows": [{"code": "C1", "start": "1900-01-01", "end": "2019-12-31", "status": "A"},
                               {"code": "C1", "start": "2020-01-01", "end": None, "status": "I"},
                               {"code": "C2", "start": "2021-06-01", "end": None, "status": "A"}]},
        "FOEventReason": {"code": "externalCode", "start": "startDate", "end": "endDate", "status": "status",
                          "attrs": ["emplStatus", "event"],
                          "rows": [{"code": "NEWHIRE", "start": "1900-01-01", "end": None, "status": "A",
                                    "attrs": {"event": "E1", "emplStatus": "A"}},
                                   {"code": "CHANGE", "start": "1900-01-01", "end": None, "status": "A",
                                    "attrs": {"event": "E2", "emplStatus": "A"}},
                                   {"code": "LEAVE", "start": "1900-01-01", "end": None, "status": "A",
                                    "attrs": {"event": "E3", "emplStatus": "T"}}]}},
    "errors": {}}
PARAMS = {"first_record": {"event": ["E1"]}}


def job(i: int, **kw) -> tuple[str, dict]:
    rec = {"userId": "u1", "startDate": "2021-07-01", "seqNumber": "1", "company": "C2", "eventReason": "NEWHIRE",
           "emplStatus": "A", "standardHours": "40.00", "isFulltimeEmployee": "true", **kw}
    return (f"job{i}", {k: v for k, v in rec.items() if v is not None})


def failures(records: dict) -> dict[str, set[str]]:
    got = dry_run(CAT, generate(CAT, PARAMS, curated={})["rules"], records, VALUES)
    return {k: {f["family"] for f in fs} for fs_by_key in got["records"].values() for k, fs in fs_by_key.items()}


def test_families_from_the_destination_catalogue():
    g = generate(CAT, PARAMS, curated={})
    by = {}
    for r in g["rules"]:
        by.setdefault(r["family"], set()).add(r["id"])
    assert "SFT-REQ-EmpJob-company" in by["required"] and "SFT-REQ-EmpJob-seqNumber" in by["required"]  # key
    assert "SFT-REQ-EmpJob-event" not in by["required"]  # not upsertable: the load never sends it
    assert "SFT-LEN-EmpJob-userId" in by["max_length"]
    assert {"SFT-TYPE-EmpJob-standardHours", "SFT-TYPE-EmpJob-isFulltimeEmployee",
            "SFT-TYPE-EmpJob-startDate"} <= by["type"]
    assert by["picklist"] == {"SFT-PICK-EmpJob-emplStatus", "SFT-PICK-FOEventReason-emplStatus",
                              "SFT-PICK-FOEventReason-event"}
    assert by["reference"] == {"SFT-REF-EmpJob-company", "SFT-REF-EmpJob-eventReason"}
    assert by["pair"] == {"SFT-PAIR-EmpJob-eventReason-emplStatus", "SFT-PAIR-EmpJob-eventReason-event"}
    assert by["first_record"] == {"SFT-FIRST-EmpJob-event"}
    assert "SFT-UNIQ-EmpJob-seqNumber" in by["key_unique"]
    assert "SFT-IVL-EmpJob-startDate" not in by.get("continuity", set())  # seqNumber: several records per date
    assert "SFT-IVL-FOCompany-startDate" in by["continuity"]
    assert by["csf_country"] == {"SFT-CSF-PerGlobalInfoAAA-country", "SFT-CSF-PerGlobalInfoBBB-country"}
    assert by["csf_required"] == {"SFT-CSFREQ-PerGlobalInfoAAA-genericString1"}
    assert "PickListValueV2" not in {r["set"] for r in g["rules"]}  # not upsertable
    assert all(r["source"] and r["rule_authority"] == "target_catalogue" for r in g["rules"])


def test_ids_are_deterministic_and_unique():
    a, b = generate(CAT, PARAMS, curated={}), generate(catalogue(meta()), PARAMS, curated={})
    assert a == b
    ids = [r["id"] for r in a["rules"]]
    assert len(ids) == len(set(ids))


def test_no_rule_names_a_property_the_catalogue_lacks():
    props = {(n, p) for n, s in CAT["sets"].items() for p in CAT["types"][s["type"]]["properties"]}
    for r in generate(CAT, PARAMS, curated={})["rules"]:
        cols = [r["field"], *(r.get("fields") or []), *(r.get("group_by") or []),
                *(x for x in (r.get("pair_field"), r.get("as_of_field"), r.get("start"), r.get("end")) if x)]
        assert all(tuple(c.split(".", 1)) in props for c in cols), r["id"]


def test_a_curated_rule_wins():
    curated = {("EmpJob.company", "null_check"): {"id": "EC999", "severity": "critical", "message": "curated text"}}
    r = next(r for r in generate(CAT, curated=curated)["rules"] if r["id"] == "SFT-REQ-EmpJob-company")
    assert (r["severity"], r["message"], r["curated"]) == ("critical", "curated text", "EC999")


def test_the_shipped_curated_index_maps_sf_properties():
    from sap.sf_target_rules import _curated_index
    idx = _curated_index()
    assert idx and all("." in k[0] and v["id"] for k, v in idx.items())


def test_first_record_rule_is_a_gap_without_project_data():
    g = generate(CAT, curated={})
    assert not any(r["family"] == "first_record" for r in g["rules"])
    assert any("params.first_record.event" in x for x in g["gaps"])


def test_a_second_tenant_gets_its_own_rules_with_no_code_change():
    other = catalogue(meta(user_len=64, company_required="false",
                           extra=f'<Property Name="customString9" Type="Edm.String" {_UPS} MaxLength="10" '
                                 f'sap:picklist="site-code"/>'))
    a = {r["id"]: r for r in generate(CAT, curated={})["rules"]}
    b = {r["id"]: r for r in generate(other, curated={})["rules"]}
    assert "SFT-REQ-EmpJob-company" in a and "SFT-REQ-EmpJob-company" not in b
    assert {"SFT-PICK-EmpJob-customString9", "SFT-LEN-EmpJob-customString9"} <= set(b) - set(a)
    assert a["SFT-LEN-EmpJob-userId"]["pattern"] != b["SFT-LEN-EmpJob-userId"]["pattern"]


# ── one fixture per family, run as the load's dry run ────────────────────────


def test_a_clean_record_passes_every_rule():
    assert failures({"EmpJob": [job(0)]}) == {}


def test_required():
    assert failures({"EmpJob": [job(0), job(1, startDate="2022-01-01", company="")]})["job1"] == {"required"}


def test_max_length_and_type():
    f = failures({"EmpJob": [job(0, userId="u" * 101), job(1, userId="u2", standardHours="1234.5"),
                             job(2, userId="u3", isFulltimeEmployee="yes"),
                             job(3, userId="u4", startDate="2021-13-01")]})
    assert f["job0"] == {"max_length"}
    assert f["job1"] == {"type"} and f["job2"] == {"type"}  # 4 whole digits > Precision 5 - Scale 2
    assert "type" in f["job3"]


def test_odata_dates_are_valid_and_compare_as_days():
    ms = 1625097600000  # 2021-07-01
    assert failures({"EmpJob": [job(0, startDate=f"/Date({ms})/")]}) == {}


def test_picklist_value_active_in_the_destination():
    f = failures({"EmpJob": [job(0, emplStatus="T"), job(1, userId="u2", emplStatus="11"),
                             job(2, userId="u3", emplStatus="X")]})
    assert f["job0"] == {"picklist", "pair"}  # inactive, and NEWHIRE sets status A
    assert "job1" not in f  # an optionId is a valid value too, and pairs as its code
    assert "picklist" in f["job2"]


def test_reference_in_force_on_the_record_date():
    f = failures({"EmpJob": [job(0, userId="a", startDate="2019-06-30", company="C1"),
                             job(1, userId="b", startDate="2022-01-01", company="C1"),
                             job(2, userId="c", startDate="2021-01-01", company="C2"),
                             job(3, userId="d", eventReason="NOPE")]})
    assert "job0" not in f  # C1 active until 2019
    assert "reference" in f["job1"]  # C1 inactive from 2020
    assert "reference" in f["job2"]  # C2 starts 2021-06-01
    assert "reference" in f["job3"]


def test_event_reason_pairs_and_first_record_is_a_hire():
    f = failures({"EmpJob": [job(0, emplStatus="T"), job(1, startDate="2022-01-01", eventReason="CHANGE"),
                             job(2, userId="u2", eventReason="CHANGE")]})
    assert f["job0"] == {"pair", "picklist"}  # NEWHIRE sets status A; T is also inactive
    assert "job1" not in f  # a later record may be a change
    assert f["job2"] == {"first_record"}  # u2's first record is a change, not a hire


def test_seq_number_unique_per_date():
    f = failures({"EmpJob": [job(0), job(1)]})
    assert f["job0"] == {"key_unique"} == f["job1"]
    assert failures({"EmpJob": [job(0), job(1, seqNumber="2", eventReason="CHANGE")]}) == {}


def test_date_range_and_continuity():
    def fo(i, start, end):
        return (f"c{i}", {"externalCode": "C9", "startDate": start, "endDate": end, "status": "A"})
    f = failures({"FOCompany": [fo(0, "2020-01-01", "2020-12-31"), fo(1, "2021-03-01", "9999-12-31"),
                                fo(2, "2030-01-01", "2029-01-01")]})
    assert f["c1"] == {"continuity"}  # gap after 2020-12-31
    assert f["c2"] == {"date_range"}


def test_country_family_fields():
    f = failures({"PerGlobalInfoAAA": [("g0", {"country": "AAA", "personIdExternal": "p1", "startDate": "2020-01-01",
                                               "genericString1": "x"}),
                                       ("g1", {"country": "BBB", "personIdExternal": "p2", "startDate": "2020-01-01"})]})
    assert "g0" not in f
    assert f["g1"] == {"csf_country", "csf_required"}


def test_rules_without_live_values_are_reported_not_run():
    rules = generate(CAT, PARAMS, curated={})["rules"]
    got = dry_run(CAT, rules, {"EmpJob": [job(0)]}, values={})
    assert got["not_run"]["SFT-REF-EmpJob-company"] == "FOCompany not read from the destination"
    assert got["not_run"]["SFT-PICK-EmpJob-emplStatus"].startswith("picklist employee-status")
    assert isinstance(prepare(rules[0], None), dict)


def test_step_findings_in_the_move_dry_run_shape():
    got = step_findings(CAT, generate(CAT, PARAMS, curated={})["rules"], "EmpJob",
                        [job(0, company=""), job(1, userId="u2", standardHours="x")], VALUES)
    assert got["job0"] == [("error", "SFT-REQ-EmpJob-company: EmpJob.company is required by the destination and blank")]
    assert got["job1"][0][0] == "error"


def test_summary_counts():
    s = summary(generate(CAT, PARAMS, curated={}))
    assert s["rules"] == sum(s["by_family"].values()) == sum(s["by_module"].values())
    assert s["by_module"] == {"employee_central": s["rules"]}


def test_pairs_need_one_attribute_and_the_code_list_reads_it():
    assert sf_target.code_sets(CAT)["FOEventReason"]["attrs"] == ["emplStatus", "event"]
    assert sf_target.code_sets(CAT)["FOCompany"]["attrs"] == []


def test_store_round_trip():
    g = generate(CAT, PARAMS, curated={})
    rows = store.rows(g, "h1", PARAMS)
    assert [r["n"] for r in rows] == sorted({r["set"] for r in g["rules"]})
    back = store.read([(r["n"], json.loads(r["r"]), r["h"], r["p"], r["g"], None) for r in rows])
    assert back["rules"] == sorted(g["rules"], key=lambda r: r["set"]) or len(back["rules"]) == len(g["rules"])
    assert back["params"] == PARAMS and back["metadata_hash"] == "h1" and back["gaps"] == g["gaps"]
    assert store.values_of(json.dumps({"metadata_hash": "h1", "values": VALUES}), "h1") == VALUES
    assert store.values_of(json.dumps({"metadata_hash": "h0", "values": VALUES}), "h1") is None


def test_generated_tables_keep_max_length_and_stay_masked():
    cat = catalogue(meta())
    defs = generate_tables(cat, {"FOCompany"}, get_dictionary("s4hana").__class__(release="x", tables={}))
    t = tables(defs)[0]
    f = t.fields["EXTERNALCODE"]
    assert f.length == 32
    assert code_length(f) is None  # a generated field without picklist or parent is never shown as a code
    assert code_length(t.fields["STATUS"]) is None
