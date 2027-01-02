"""Technical-user authorisation templates generated from the SAP interface register (slices C14 and S10).

Acceptance: the templates fail to build when the register gains an interface without an authorisation entry; every
grant is cited or marked unverified; the generated documents are current; every BAPI the write paths name is in the
guide; and the ABAP read role for material_master covers exactly what that module sends on the fake connector.
"""
from __future__ import annotations

import re
from pathlib import Path

import pandas as pd
import pytest
import yaml

from sap import authorisations as auth
from sap import interface_register as ir
from tests.sap.fake_rfc import FakeRFCConnector
from tests.sap.test_interface_policy import _extract

ROOT = Path(__file__).resolve().parents[2]
RFC_NAME = auth.catalogue().objects["S_RFC"]["fields"][1]  # a literal here would read as a function module name


@pytest.fixture(autouse=True)
def _no_deployment_policy(monkeypatch):
    monkeypatch.delenv(ir.POLICY_ENV, raising=False)


def _register_with(tmp_path: Path, extra: dict) -> ir.Register:
    doc = yaml.safe_load(ir.REGISTER_PATH.read_text())
    doc["interfaces"].append(extra)
    p = tmp_path / "interfaces.yaml"
    p.write_text(yaml.safe_dump(doc))
    return ir.load(p)


NEW = {"id": "sf.odata_v2.new_api", "kind": "http", "systems": ["successfactors"], "access": "read",
       "paths": ["/odata/v2/NewApi"], "state": "documented-rest", "unverified": True}


def test_the_catalogue_loads_and_holds_every_register_interface():
    cat = auth.load()
    assert set(cat.entries) == set(ir.register().by_id)


def test_a_register_interface_without_an_authorisation_entry_fails(tmp_path):
    reg = _register_with(tmp_path, NEW)
    with pytest.raises(auth.AuthorisationError, match="without an authorisation entry.*sf.odata_v2.new_api"):
        auth.load(register=reg)


def test_an_entry_for_an_interface_the_register_does_not_hold_fails(tmp_path):
    doc = yaml.safe_load(auth.AUTH_PATH.read_text())
    doc["interfaces"]["BAPI_INVENTED_NAME"] = {"roles": ["write"]}
    p = tmp_path / "authorisations.yaml"
    p.write_text(yaml.safe_dump(doc))
    with pytest.raises(auth.AuthorisationError, match="does not hold: BAPI_INVENTED_NAME"):
        auth.load(p)


@pytest.mark.parametrize("grant, msg", [
    ({"scope": "x.read"}, "needs a public source or unverified"),
    ({"scope": "x.read", "source": "http://example.org"}, "https URL"),
    ({"object": "S_NOT_IN_CATALOGUE", "unverified": True}, "not in the objects catalogue"),
    ({"object": "S_RFC", "values": {"NOFIELD": ["1"]}, "unverified": True}, "has no field NOFIELD"),
    ({"scope": "a", "permission": "b", "unverified": True}, "exactly one of"),
])
def test_an_uncited_or_malformed_grant_fails(tmp_path, grant, msg):
    doc = yaml.safe_load(auth.AUTH_PATH.read_text())
    doc["interfaces"]["concur.list_item_v4"] = {"roles": ["load"], "grants": [grant]}
    p = tmp_path / "authorisations.yaml"
    p.write_text(yaml.safe_dump(doc))
    with pytest.raises(auth.AuthorisationError, match=msg):
        auth.load(p)


def test_every_row_is_cited_meridian_or_unverified_and_a_cited_row_has_an_sap_source():
    for rows in auth.templates().values():
        for r in rows:
            assert r.status in ("cited", "meridian", "unverified")
            if r.status == "cited":
                host = r.source.split("/")[2]
                assert host.endswith(("sap.com", "concur.com")), r


def test_the_generated_documents_are_current():
    from scripts.gen_auth_templates import main

    assert main(["--check"]) == 0


def test_every_bapi_of_the_write_paths_is_in_the_guide():
    """S10: every function module the write paths send (a quoted name; BAPI_MLTX in a comment is a structure)."""
    guide = (ROOT / "docs/sap/authorisations.md").read_text()
    names: set[str] = set()
    for f in ("sap/bapi_create.py", "sap/bapi_writeback.py"):
        names |= set(re.findall(r"[\"'](BAPI_[A-Z0-9_]+)[\"']", (ROOT / f).read_text()))
    assert len(names) >= 10
    assert all(f"`{n}`" in guide or f"| {n} |" in guide for n in names), sorted(n for n in names if n not in guide)


def test_every_write_bapi_is_in_the_write_role_with_s_rfc():
    rows = auth.rows_for("ecc", "write")
    rfc = {r.values for r in rows if r.name == "S_RFC" and r.field == RFC_NAME}
    called = {e.id for e in ir.register().entries if e.kind == "rfc" and e.access == "write" and e.called
              and "ecc" in e.systems}
    assert called <= rfc
    assert not {r.values for r in auth.rows_for("ecc", "read") if r.field == RFC_NAME} & {
        "BAPI_MATERIAL_SAVEDATA", "BAPI_TRANSACTION_COMMIT"}, "the read role must not hold a write BAPI"


def test_a_role_of_metadata_probes_alone_is_not_generated():
    tpl = auth.templates()
    assert ("ewm", "write") not in tpl and ("ecc", "load") not in tpl
    assert {("ecc", "read"), ("ecc", "write"), ("s4hana_onprem", "load"), ("successfactors", "load")} <= set(tpl)


def test_the_material_master_read_role_covers_what_the_module_sends(monkeypatch):
    """C14 acceptance: every function module and table an extraction of material_master sends on the fake connector
    is granted by the ECC read role, and the module's own line names only tables its extraction plan reads."""
    from sap.ddic import dictionary_for_system
    from sap.extraction_plan import plan_modules

    plan = plan_modules(["material_master"], dictionary_for_system("ecc"), system_type="ecc")
    tables = {t: pd.DataFrame({f: [] for f in ["MANDT", *sorted(p.fields)]}) for t, p in plan.items()}
    with ir.recording() as ledger:
        fake = FakeRFCConnector(tables)
        fake.interface_guard.bind("any", "MERIDIAN_RFC")
        _extract(fake, monkeypatch, modules=("material_master",))
    sent_fms = {r["interface"] for r in ledger.rows()}
    read_tables = {p["QUERY_TABLE"] for f in fake.fakes for fm, p in f.calls if fm == "RFC_READ_TABLE"}
    rows = auth.rows_for("ecc", "read")
    granted_fms = {r.values for r in rows if r.name == "S_RFC" and r.field == RFC_NAME}
    granted_tables = {t for r in rows if r.name == "S_TABU_NAM" and r.field == "TABLE" for t in r.values.split(", ")}
    own = {t for r in rows if r.name == "S_TABU_NAM" and r.field == "TABLE" and r.scope == "material_master"
           for t in r.values.split(", ")}
    assert sent_fms and sent_fms <= granted_fms, sent_fms - granted_fms
    assert len(read_tables) > 20 and read_tables <= granted_tables, read_tables - granted_tables
    alone = {t for t, p in plan.items() if "material_master" in p.modules}
    # planned with every module, a shared customising table (T077K) is listed under the module that needs it first
    assert own and own <= alone and alone <= granted_tables, (own - alone, alone - granted_tables)


def test_successfactors_permissions_cover_every_entity_read_or_written():
    for role in ("read", "write"):
        rows = [r for r in auth.rows_for("successfactors", role) if r.kind == "permission"]
        covered = {e for r in rows for e in r.values.split(", ")}
        assert set(auth.sf_entities(role)) <= covered, set(auth.sf_entities(role)) - covered


def test_s_rfc_names_the_function_group_from_sap_files_where_they_have_one():
    r = next(r for r in auth.rows_for("ecc", "read") if r.name == "S_RFC" and r.interfaces == "RFC_READ_TABLE")
    assert f"{RFC_NAME} SDTX" in r.note  # SAP's classification file gives RFC_READ_TABLE's group


def test_a_read_role_never_carries_a_change_activity_and_each_role_names_its_credential():
    """The read role is the extraction user's (the read credential); write and load go to the separate write
    credential (api/services/write_credential.py). A read line with ACTVT 01, 02 or 06 would let the read user
    change data."""
    from sap import authorisations as auth

    bad = [(st, r.name, r.values) for (st, role), rows in auth.templates().items() if role == "read" for r in rows
           if r.kind == "object" and r.field == "ACTVT"
           and {v.strip() for v in r.values.split(",")} & auth.CHANGE_ACTIVITIES]
    assert bad == []
    assert set(auth.ROLE_CREDENTIAL) == set(auth.ROLES)
    assert "read credential" in auth.ROLE_CREDENTIAL["read"]
    assert all("write credential" in auth.ROLE_CREDENTIAL[r] for r in ("write", "load"))
