"""Mapping packs (slice L3): the canonical HR model, packs as data, validation and provenance.

Fixtures are synthetic (tests/fixtures/mapping_packs): three people with history in SAP HCM infotypes and OM
objects, and a flat CSV export. The destination catalogue is a $metadata fragment written here with SAP's
documented entity and property names; the acceptance run against a real tenant's cached $metadata is offline and
outside the repo."""
import copy
from pathlib import Path

import pandas as pd
import pytest

from api.services.migration import instance_move as im
from api.services.migration import mapping_packs as mp
from checks.frames import TableFrames
from sap.ddic import get_dictionary
from sap.successfactors import catalogue

FIX = Path(__file__).parent / "fixtures" / "mapping_packs"
_UPS = 'sap:upsertable="true"'


def _edmx(entities: dict[str, dict[str, str]], keys: dict[str, list[str]] | None = None,
          read_only: set[str] = frozenset(), not_upsertable: set[str] = frozenset()) -> str:
    """A $metadata document: {entity set: {property: Edm type}}; ``read_only`` holds Entity.property names the
    destination marks sap:upsertable="false", ``not_upsertable`` whole entity sets."""
    keys = keys or {}
    types, sets = [], []
    for ent, props in entities.items():
        ks = keys.get(ent) or [next(iter(props))]
        body = "".join(f'<Property Name="{p}" Type="{t}" sap:required="{str(p in ks).lower()}" '
                       f'sap:upsertable="{str(f"{ent}.{p}" not in read_only).lower()}"/>' for p, t in props.items())
        kref = "".join(f'<PropertyRef Name="{k}"/>' for k in ks)
        up = "false" if ent in not_upsertable else "true"
        types.append(f'<EntityType Name="{ent}" sap:upsertable="{up}"><Key>{kref}</Key>{body}</EntityType>')
        sets.append(f'<EntitySet Name="{ent}" EntityType="SFOData.{ent}" sap:upsertable="{up}"/>')
    return ('<?xml version="1.0"?><edmx:Edmx xmlns:edmx="http://schemas.microsoft.com/ado/2007/06/edmx" '
            'xmlns:sap="http://www.successfactors.com/edm/sap"><edmx:DataServices><Schema Namespace="SFOData" '
            'xmlns="http://schemas.microsoft.com/ado/2008/09/edm">' + "".join(types)
            + '<EntityContainer Name="EntityContainer">' + "".join(sets) + "</EntityContainer></Schema>"
            "</edmx:DataServices></edmx:Edmx>")


def _catalogue_of_target_map(drop: set[str] = frozenset(), read_only: set[str] = frozenset()) -> dict:
    """A destination that has every property the SF target map writes, less ``drop`` (Entity.property)."""
    tmap = mp._target_file("successfactors")
    ents = {}
    for name, spec in tmap["entities"].items():
        ent = name.replace("*", "1")
        props = {p: "Edm.String" for p in spec["fields"] if f"{ent}.{p}" not in drop}
        if props:
            ents[ent] = props
    return catalogue(_edmx(ents, read_only=read_only))


def _csv_sources(folder: str) -> dict[str, pd.DataFrame]:
    return mp.file_sources({p.name: p.read_bytes() for p in sorted((FIX / folder).glob("*.csv"))})


def _hcm_pack() -> dict:
    """The shipped SAP HCM pack with a project's value maps filled in (synthetic T548Y and T530 codes)."""
    pack = copy.deepcopy(mp.shipped()["sap_hcm_infotypes"])
    pack["value_maps"]["employment_date.date_type"] = {"01": "original_start", "02": "seniority"}
    pack["value_maps"]["employment_event.event_reason"] = {"01": "HIRNEW", "02": "TERRES", "03": "DATACHG"}
    return pack


# ── the model and the shipped packs ─────────────────────────────────────────


def test_canonical_model_covers_every_area():
    tables = mp.canonical()["tables"]
    for t in ("person", "person_name", "national_id", "address", "email", "phone", "emergency_contact", "dependant",
              "employment", "job", "compensation", "pay_recurring", "pay_non_recurring", "payment_info",
              "work_permit", "org_unit", "position", "job_code", "performance_rating", "goal",
              "succession_nomination", "talent_pool"):
        assert t in tables, t
    for name, t in tables.items():
        assert set(t["keys"]) <= set(t["fields"]), name
        assert not t.get("interval") or {"valid_from", "valid_to"} <= set(t["fields"]), name


def test_shipped_packs_are_the_three():
    assert set(mp.shipped()) == {"ecc_customer_vendor", "generic_hr_csv", "sap_business_partner", "sap_documents",
                                 "sap_finance", "sap_hcm_infotypes", "sap_material", "sap_operations", "sf_to_sf",
                                 "spreadsheet_sf_import"}


def test_hcm_pack_uses_only_ddic_names():
    """Every infotype and OM field the pack reads is in Meridian's SAP standard DDIC bundle."""
    pack = mp.shipped()["sap_hcm_infotypes"]
    tables = mp.source_tables(pack)
    assert {"PA0000", "PA0001", "PA0002", "PA0006", "PA0008", "PA0009", "PA0014", "PA0015", "PA0021", "PA0041",
            "PA0105", "PA0185", "HRP1000", "HRP1001"} <= set(tables)
    fields = mp.source_fields_sap(get_dictionary("ecc6"), tables)
    assert set(fields) == set(tables)
    v = mp.validate(pack, fields)
    assert v["errors"] == [], v["errors"]


def test_sf_to_sf_is_the_inverse_of_the_target_map():
    assert mp.shipped()["sf_to_sf"]["maps"] == mp.sf_to_sf_pack()["maps"]
    v = mp.validate(mp.shipped()["sf_to_sf"], None, _catalogue_of_target_map())
    assert v["errors"] == [] and v["counts"]["unknown_target"] == 0


def test_every_pack_validates_against_a_full_destination():
    cat = _catalogue_of_target_map()
    for pid, pack in mp.shipped().items():
        if pack.get("target", "successfactors") != "successfactors":
            continue  # an SAP target (sap_material, sap_master_data): checked against the DDIC in its own suite
        v = mp.validate(pack, None, cat)
        assert v["errors"] == [], (pid, v["errors"])


# ── validation reports, never drops ─────────────────────────────────────────


def test_unknown_target_property_fails():
    cat = _catalogue_of_target_map(drop={"EmpJob.jobTitle"})
    v = mp.validate(mp.shipped()["spreadsheet_sf_import"], None, cat)
    assert not v["valid"]
    assert [e["name"] for e in v["errors"]] == ["EmpJob.jobTitle"]
    assert v["counts"]["unknown_target"] == 1


def test_missing_target_entity_and_read_only_property_are_reported():
    cat = _catalogue_of_target_map(drop={f"TalentPool.{p}" for p in mp._target_file("successfactors")["entities"]
                                         ["TalentPool"]["fields"]}, read_only={"EmpJob.fte"})
    v = mp.validate(mp.shipped()["spreadsheet_sf_import"], None, cat)
    assert any(w["name"] == "EmpJob.fte" and "not upsertable" in w["message"] for w in v["warnings"])
    assert [(e["name"], e["message"]) for e in v["errors"]] == [("TalentPool", "the destination has no such entity set")]


def test_unknown_source_field_and_canonical_name_fail():
    pack = {"pack": "x", "maps": [{"to": "person", "from": "PA0002", "fields": {"person_id": "PERNR",
                                                                             "birth_date": "NOSUCHFIELD",
                                                                             "shoe_size": "GBDAT"}}]}
    v = mp.validate(pack, mp.source_fields_sap(get_dictionary("ecc6"), ["PA0002"]))
    names = {e["name"] for e in v["errors"]}
    assert names == {"PA0002.NOSUCHFIELD", "person.shoe_size"}


def test_lookup_without_match_is_an_error():
    pack = {"pack": "x", "maps": [{"to": "job", "from": "f", "fields": {"person_id": "id"}}],
            "derive": [{"set": "job.job_title", "from": [{"lookup": "job_code.name", "on": {"job_code": "job_code"}}]}]}
    v = mp.validate(pack)
    assert any("match" in e["message"] for e in v["errors"])


def test_file_profile_is_the_file_headers():
    src = _csv_sources("csv")
    fields = mp.source_fields_file(src)
    pack = copy.deepcopy(mp.shipped()["spreadsheet_sf_import"])
    assert mp.validate(pack, fields)["errors"] == []
    pack["maps"][0]["fields"]["birth_date"] = "date_of_birth"
    assert [e["name"] for e in mp.validate(pack, fields)["errors"]] == ["employees.date_of_birth"]


# ── apply: value maps, defaults, derive, provenance, templates ──────────────


def _tiny(**extra) -> dict:
    return {"pack": "t", "target": "successfactors",
            "maps": [{"to": "job", "from": "jobs", "fields": {"person_id": "id", "valid_from": "start",
                                                                "job_code": "code", "position": "pos",
                                                                "employment_type": "kind"}},
                     {"to": "job_code", "from": "codes", "fields": {"job_code": "code", "valid_from": "start",
                                                                      "name": "name", "pay_grade": "grade"}},
                     {"to": "position", "from": "positions", "fields": {"position_id": "pos", "valid_from": "start",
                                                                          "pay_grade": "grade"}}],
            "derive": [{"set": "job.job_title", "from": [{"lookup": "job_code.name", "match": {"job_code": "job_code"}}]},
                       {"set": "job.pay_grade", "from": [
                           {"lookup": "position.pay_grade", "match": {"position": "position_id"}},
                           {"lookup": "job_code.pay_grade", "match": {"job_code": "job_code"}}]}],
            **extra}


def _tiny_sources() -> dict[str, pd.DataFrame]:
    return {"jobs": pd.DataFrame({"id": ["p1", "p2", "p3"], "start": ["20200101", "2021-05-01", "2022-01-01"],
                                  "code": ["J1", "J2", "J1"], "pos": ["S1", "S2", ""], "kind": ["R", "T", ""]}),
            "codes": pd.DataFrame({"code": ["J1", "J2"], "start": ["2000-01-01", "2000-01-01"],
                                   "name": ["Planner", "Lead"], "grade": ["G1", "G2"]}),
            "positions": pd.DataFrame({"pos": ["S1", "S2"], "start": ["2000-01-01", "2000-01-01"], "grade": ["", "G9"]})}


def test_value_maps_apply_and_misses_are_listed():
    c, rep = mp.to_canonical(_tiny(value_maps={"job.employment_type": {"R": "regular"}}), _tiny_sources())
    assert list(c.data["job"]["employment_type"]) == ["regular", "T", ""]
    assert rep["unmapped_values"] == {"job.employment_type": ["T"]}


def test_iso_alpha3_value_map():
    pack = {"pack": "t", "maps": [{"to": "person_name", "from": "p", "fields": {"person_id": "id", "nationality": "n"}}],
            "value_maps": {"person_name.nationality": "@iso_alpha3"}}
    c, _ = mp.to_canonical(pack, {"p": pd.DataFrame({"id": ["1"], "n": ["DE"]})})
    assert c.data["person_name"]["nationality"][0] == "DEU"


def test_default_fills_blanks_only():
    c, rep = mp.to_canonical(_tiny(defaults={"job.employment_type": "regular"}), _tiny_sources())
    assert list(c.data["job"]["employment_type"]) == ["R", "T", "regular"]
    assert list(c.prov["job"]["employment_type"]) == ["source:jobs.kind", "source:jobs.kind", "default"]
    assert rep["defaulted"] == {"job.employment_type": 1}


def test_derive_title_from_job_code_and_pay_grade_position_then_job_code():
    c, rep = mp.to_canonical(_tiny(), _tiny_sources())
    job = c.data["job"]
    assert list(job["valid_from"]) == ["2020-01-01", "2021-05-01", "2022-01-01"]
    assert list(job["job_title"]) == ["Planner", "Lead", "Planner"]
    # p1's position S1 has no grade: the job code's; p2's position S2 has one; p3 has no position: the job code's
    assert list(job["pay_grade"]) == ["G1", "G9", "G1"]
    assert c.prov["job"]["pay_grade"][1] == "derived:position.pay_grade"
    assert c.prov["job"]["pay_grade"][0] == "derived:job_code.pay_grade"


def test_lookup_is_as_of_the_row_date():
    left = pd.DataFrame({"person_id": ["1", "1"], "valid_from": ["2020-01-01", "2023-06-01"]})
    right = pd.DataFrame({"person_id": ["1", "1"], "valid_from": ["2019-01-01", "2023-01-01"],
                          "valid_to": ["2022-12-31", "9999-12-31"], "fte": ["0.5", "1.0"]})
    assert list(mp._lookup(left, right, {"person_id": "person_id"}, "fte")) == ["0.5", "1.0"]


def test_template_fills_blanks_and_adds_keys_under_fill_blanks():
    tpl = {"job_code": pd.DataFrame({"job_code": ["J1", "J3"], "valid_from": ["2000-01-01", "2000-01-01"],
                                     "name": ["Other name", "New job"], "job_level": ["L2", "L3"]})}
    c, rep = mp.to_canonical(_tiny(), _tiny_sources(), tpl)
    jc = c.data["job_code"].set_index("job_code")
    assert jc.loc["J1", "name"] == "Planner" and jc.loc["J1", "job_level"] == "L2"
    assert jc.loc["J3", "name"] == "New job"
    assert c.prov["job_code"].loc[c.data["job_code"]["job_code"] == "J1", "job_level"].item() == "template"


def test_template_wins_when_the_policy_says_so():
    tpl = {"job_code": pd.DataFrame({"job_code": ["J1"], "valid_from": ["2000-01-01"], "name": ["Renamed"]})}
    c, _ = mp.to_canonical(_tiny(merge_policy={"template": "template_wins"}), _tiny_sources(), tpl)
    assert c.data["job_code"].set_index("job_code").loc["J1", "name"] == "Renamed"


def test_rows_carry_provenance_and_counts():
    cat = _catalogue_of_target_map()
    res = mp.apply(_tiny(), _tiny_sources(), cat)
    key, rec, prov = res["rows"]["EmpJob"][0]
    assert rec["jobTitle"] == "Planner" and prov["jobTitle"] == "derived:job_code.name"
    assert prov["jobCode"] == "source:jobs.code"
    assert res["report"]["cells"]["derived"] >= 6
    assert res["report"]["entities"]["EmpJob"]["derived"] == 2


# ── the two synthetic sources, end to end ───────────────────────────────────


def test_sap_hcm_extract_maps_to_sf_rows():
    cat = _catalogue_of_target_map()
    res = mp.apply(_hcm_pack(), _csv_sources("hcm"), cat)
    rows, rep = res["rows"], res["report"]
    assert rep["missing_sources"] == []
    assert {e: len(r) for e, r in rows.items() if e in ("PerPerson", "PerPersonal", "EmpJob", "EmpEmployment",
                                                         "EmpEmploymentTermination", "EmpPayCompRecurring",
                                                         "Position", "FOJobCode")} == {
        "PerPerson": 3, "PerPersonal": 4, "EmpJob": 5, "EmpEmployment": 3, "EmpEmploymentTermination": 1,
        "EmpPayCompRecurring": 7, "Position": 5, "FOJobCode": 2}
    job = {(r["userId"], r["startDate"]): r for _, r, _ in rows["EmpJob"]}
    moved = job[("00001001", "2022-07-01")]
    assert moved["location"] == "P200" and moved["eventReason"] == "DATACHG"
    assert moved["jobTitle"] == "Engineer" and moved["managerId"] == "00001003"
    assert job[("00001003", "2018-06-01")]["managerId"] == "NO_MANAGER"
    # the leave (PA0000 withdrawal, after PA0001 ended) is its own row, the last PA0001 values carried forward
    assert job[("00001002", "2023-04-01")]["eventReason"] == "TERRES" and job[("00001002", "2023-04-01")]["location"] == "P100"
    emp = {r["userId"]: r for _, r, _ in rows["EmpEmployment"]}
    assert emp["00001001"]["startDate"] == "2019-03-01" and emp["00001001"]["originalStartDate"] == "2019-03-01"
    assert emp["00001001"]["seniorityDate"] == "2017-01-01"
    term = rows["EmpEmploymentTermination"][0][1]
    assert term == {"personIdExternal": "00001002", "userId": "00001002", "endDate": "2023-03-31",
                    "eventReason": "TERRES"}
    personal = [r for _, r, _ in rows["PerPersonal"] if r["personIdExternal"] == "00001001"]
    assert [r["lastName"] for r in personal] == ["Example", "Sample"] and personal[0]["nationality"] == "DEU"
    assert personal[0]["gender"] == "M"
    rel = rows["PerPersonRelationship"][0][1]
    assert rel["relatedPersonIdExternal"] == "00001001-1"
    assert rows["PerEmergencyContacts"][0][1]["name"] == "Jordan Sample"
    pos = {r["code"]: r for _, r, _ in rows["Position"]}
    assert pos["50001002"]["jobCode"] == "50002001" and pos["50001002"]["department"] == "50000002"
    assert pos["50001002"]["parentPosition"] == "50001001"
    # time off and deductions: PA2001, PA2002 and PA2006 are not in the DDIC bundle, so no map reads them (a template
    # collects them); wage-type deductions stay in pay_recurring and pay_non_recurring
    assert rep["canonical_without_source"] == ["absence", "goal", "one_time_deduction", "performance_rating",
                                               "recurring_deduction", "succession_nomination", "talent_pool",
                                               "time_account", "time_account_opening", "time_record", "work_permit"]
    banks = {r["externalCode"]: r for _, r, _ in rows["Bank"]}
    assert banks["10000000"]["bankCountry"] == "DEU" and banks["10000000"]["effectiveStatus"] == "A"
    assert rep["fields"]["rejected"] == 0 and rep["cells"]["source"] > 200


def test_csv_export_maps_to_sf_rows():
    cat = _catalogue_of_target_map()
    res = mp.apply(mp.shipped()["spreadsheet_sf_import"], _csv_sources("csv"), cat)
    rows = res["rows"]
    jobs = [r for _, r, _ in rows["EmpJob"] if r["userId"] == "E-0001"]
    assert [r["department"] for r in jobs] == ["DEP01", "DEP02"]
    # no grade in the file for the first slice: the position has none, the job code's G05 is derived; the second
    # slice's file value G05 is blank too and derives the same way
    assert all(r["payGrade"] == "G05" for r in jobs)
    assert rows["EmpWorkPermit"][0][1]["documentNumber"] == "WP-0001"
    assert "PerPhone" in rows and len(rows["PerPhone"]) == 1  # a person with no phone gives no phone row
    assert res["report"]["cells"]["default"] > 0 and res["report"]["cells"]["derived"] > 0


# ── wiring: the move's frames ───────────────────────────────────────────────


def test_into_frames_uses_the_dictionary_table_else_the_raw_table():
    d = get_dictionary("ecc6")
    frames = TableFrames({}, d)
    rows = {"EmpJob": [("k1", {"userId": "u1", "startDate": "2020-01-01", "jobCode": "J1"}, {})],
            "EmpEmploymentTermination": [("k3", {"userId": "u1", "endDate": "2023-03-31"}, {})],
            "cust_CompanyCar": [("k2", {"externalCode": "u1", "cust_plate": "CA-123"}, {})]}
    rep = mp.into_frames(frames, rows)
    assert rep["tables"]["EmpJob"] == "EMPJOBHIST"
    assert "EMPJOBHIST" in frames.frames and any(c.startswith("EMPJOBHIST.") for c in frames.frames["EMPJOBHIST"])
    assert rep["tables"]["EmpEmploymentTermination"] == "EMP_TERMINATION"  # canonical since the LZ slice
    assert rep["tables"]["cust_CompanyCar"] == "SFRAW_cust_CompanyCar"
    assert list(frames.frames["SFRAW_cust_CompanyCar"].columns) == [
        "SFRAW_cust_CompanyCar.externalCode", "SFRAW_cust_CompanyCar.cust_plate", "__raw_key__"]
    # the columns are the extract's own (SFRAW_<set>.<property>), so raw_records sends bare property names
    step = {"entity": "cust_CompanyCar", "table": "SFRAW_cust_CompanyCar"}
    assert im.raw_records(step, frames) == [("k2", {"externalCode": "u1", "cust_plate": "CA-123"})]


def test_download_modules_come_from_the_pack():
    assert mp.download_modules(mp.shipped()["sap_hcm_infotypes"], ["employee_central"]) == ["hcm"]
    assert mp.download_modules(None, ["employee_central"]) == ["employee_central"]
    assert mp.download_modules(mp.shipped()["sf_to_sf"], ["employee_central"]) == ["employee_central"]


@pytest.mark.parametrize("text_", ["not: [valid", "pack: x", "- a\n- b"])
def test_parse_rejects_what_is_not_a_pack(text_):
    with pytest.raises(mp.PackError):
        mp.parse(text_)
