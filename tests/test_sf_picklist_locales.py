"""Picklist labels through the picklist each field declares (sap:picklist), in every tenant locale, with the
fallback visible, and the locale coverage matrix. Synthetic $metadata and values; no system is contacted."""
import pandas as pd

from api.services.connectivity_manager import _sf_label_picklists
from sap.successfactors import (catalogue, label_rows, legacy_picklist_options, locale_coverage, locales,
                                merge_options, option_labels, pick_label, picklist_of, picklist_option)

EDMX = """<?xml version="1.0" encoding="utf-8"?>
<edmx:Edmx Version="1.0" xmlns:edmx="http://schemas.microsoft.com/ado/2007/06/edmx">
<edmx:DataServices><Schema Namespace="SFOData" xmlns="http://schemas.microsoft.com/ado/2008/09/edm"
  xmlns:sap="http://www.successfactors.com/edm/sap">
<EntityType Name="Job"><Key><PropertyRef Name="id"/></Key>
  <Property Name="id" Type="Edm.String"/>
  <Property Name="kindA" Type="Edm.String" sap:picklist="ListA"/>
  <Property Name="kindB" Type="Edm.String" sap:picklist="ListB"/>
  <NavigationProperty Name="ownerNav" Relationship="SFOData.job_owner" FromRole="j" ToRole="o"/></EntityType>
<EntityType Name="Owner"><Key><PropertyRef Name="id"/></Key>
  <Property Name="id" Type="Edm.String"/><Property Name="grade" Type="Edm.String" sap:picklist="ListG"/></EntityType>
<EntityType Name="Value"><Key><PropertyRef Name="code"/></Key>
  <Property Name="code" Type="Edm.String"/><Property Name="label_defaultValue" Type="Edm.String"/>
  <Property Name="label_en_GB" Type="Edm.String"/><Property Name="label_en_US" Type="Edm.String"/>
  <Property Name="label_pt_PT" Type="Edm.String"/><Property Name="label_localized" Type="Edm.String"/></EntityType>
<Association Name="job_owner"><End Role="j" Type="SFOData.Job"/><End Role="o" Type="SFOData.Owner"/></Association>
<EntityContainer Name="EC"><EntitySet Name="Job" EntityType="SFOData.Job"/>
  <EntitySet Name="Owner" EntityType="SFOData.Owner"/><EntitySet Name="Value" EntityType="SFOData.Value"/>
</EntityContainer></Schema></edmx:DataServices></edmx:Edmx>"""


def test_declared_picklist_and_tenant_locales_come_from_metadata():
    cat = catalogue(EDMX)
    assert picklist_of(cat, "Job", "kindA") == "ListA" and picklist_of(cat, "Job", "id") is None
    assert picklist_of(cat, "Job", "ownerNav.grade") == "ListG"  # through the navigation
    assert picklist_of(cat, "Missing", "x") is None
    assert locales(cat) == ["en_GB", "en_US", "pt_PT"]  # defaultValue and localized are no locales


def test_two_picklists_sharing_a_code_keep_their_own_labels():
    records = [picklist_option({"PickListV2_id": "ListA", "externalCode": "X", "label_defaultValue": "Hourly",
                                "label_en_US": "Hourly"}),
               picklist_option({"PickListV2_id": "ListB", "externalCode": "X", "label_defaultValue": "External",
                                "label_en_US": "External"})]
    frames = {"JOB": pd.DataFrame({"JOB.A": ["X"], "JOB.B": ["X"], "JOB.C": ["X"]})}
    # JOB.C names ListA in the dictionary but the tenant declares nothing: the shared code has two labels, so none
    sources = {"JOB": [("JOB.A", "Job", "kindA", None), ("JOB.B", "Job", "kindB", "ListA"),
                       ("JOB.C", "Job", "id", None)]}
    coverage = []
    _sf_label_picklists(EDMX, frames, coverage, sources, {"": {}}, records, {})
    job = frames["JOB"]
    assert job["JOB.A_LABEL"].tolist() == ["Hourly"]
    assert job["JOB.B_LABEL"].tolist() == ["External"]  # the tenant's ListB wins over the dictionary's ListA
    assert "JOB.C_LABEL" not in job
    assert job["JOB.A_LABEL_FALLBACK"].tolist() == [None]  # en_US is the default language here: no fallback
    assert {c["table"] for c in coverage} == {"PICKLIST_LABEL", "LOCALE_COVERAGE"}


def test_mdf_picklist_without_en_gb_shows_the_fallback():
    rec = picklist_option({"PickListV2_id": "ListM", "externalCode": "P", "label_defaultValue": "Permanent",
                           "label_en_US": "Permanent", "label_en_GB": None, "label_localized": "Permanent"})
    labels = option_labels([rec])
    assert pick_label(labels["ListM"]["P"], "en_GB") == ("Permanent", "defaultValue")
    rows = {r["locale"]: r for r in label_rows(labels, ["en_GB", "en_US"])}
    assert rows["en_GB"]["label"] == "Permanent" and rows["en_GB"]["fallback"] == "defaultValue"
    assert rows["en_US"]["fallback"] is None
    cells = {r["locale"]: r for r in locale_coverage(labels, {}, ["en_GB", "en_US"])}
    assert (cells["en_GB"]["filled"], cells["en_GB"]["pct"]) == (0, 0.0)  # a fallback is not coverage
    assert cells["en_US"]["pct"] == 100.0


def test_legacy_picklist_brings_its_pt_pt_label():
    options = [{"id": 501, "externalCode": "M", "status": "ACTIVE", "picklist/picklistId": "marital"},
               {"id": 502.0, "externalCode": "S", "status": "ACTIVE", "picklist/picklistId": "marital"}]
    plabels = [{"optionId": 501, "locale": "en_US", "label": "Married"},
               {"optionId": 501, "locale": "pt_PT", "label": "Casado"},
               {"optionId": 502, "locale": "en_US", "label": "Single"}]
    legacy = legacy_picklist_options(options, plabels)
    assert legacy[0]["labels"] == {"en_US": "Married", "pt_PT": "Casado"} and legacy[1]["optionId"] == "502"
    # the MDF mirror has no pt_PT; the legacy label fills it, the MDF text stays first
    mdf = [picklist_option({"PickListV2_id": "marital", "externalCode": "M", "optionId": "501",
                            "label_en_US": "Married (MDF)"})]
    merged = {o["externalCode"]: o for o in merge_options(mdf, legacy)}
    assert merged["M"]["labels"] == {"en_US": "Married (MDF)", "pt_PT": "Casado"}
    assert merged["S"]["source"] == "legacy"
    cells = {r["locale"]: r for r in locale_coverage(option_labels(list(merged.values())), {}, ["en_US", "pt_PT"])}
    assert (cells["pt_PT"]["filled"], cells["pt_PT"]["total"], cells["pt_PT"]["pct"]) == (1, 2, 50.0)


def test_matrix_covers_label_bearing_tables_and_names_their_rule():
    frames = {"ROLEENTITY": pd.DataFrame({"ROLEENTITY.NAME_EN_US": ["Fitter", "Driver"],
                                          "ROLEENTITY.NAME_EN_GB": ["Fitter", None],
                                          "ROLEENTITY.NAME_DEFAULT": ["Fitter", "Driver"],
                                          "ROLEENTITY.IS_DEFAULT": ["true", "false"]}),
              "JobProfile": pd.DataFrame({"JobProfile.name_en_GB": [" "], "JobProfile.name_defaultValue": ["Op"]})}
    rows = locale_coverage({}, frames, ["en_GB", "en_US"], {"ROLEENTITY.NAME_EN_GB": "R-GB"})
    cell = {(r["object"], r["locale"]): r for r in rows}
    assert cell[("ROLEENTITY", "en_GB")]["pct"] == 50.0 and cell[("ROLEENTITY", "en_GB")]["rule"] == "R-GB"
    assert cell[("ROLEENTITY", "defaultValue")]["filled"] == 2
    assert cell[("JobProfile", "en_GB")]["filled"] == 0  # blank text is not a label
    assert not any(r["field"] == "IS" for r in rows)  # IS_DEFAULT is no localised field


def test_discovery_records_a_refused_legacy_picklist_read():
    from workers.tasks.run_discovery import _legacy_picklists

    class Conn:
        def metadata(self, ent):
            return EDMX.replace('Name="Value"', f'Name="{ent}"')

        def read_entity_set(self, ent, select=None, **kw):
            raise RuntimeError("HTTP 403 COE0020 not permitted")

    coverage = []
    assert _legacy_picklists(Conn(), catalogue, coverage) is None
    assert coverage == [{"table": "PicklistOption", "status": "not_permitted",
                         "detail": "HTTP 403 COE0020 not permitted"}]
