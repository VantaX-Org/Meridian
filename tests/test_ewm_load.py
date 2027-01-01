"""Phase P3: SAP EWM as a load destination (api/services/migration/ewm_load.py, sap_reconcile's EWM part).

Offline: the live DDIC read of the two upload structures is a synthetic overlay (their field names are the
/SCWM/LAGP and /SCWM/LAGPS fields SAP's Storage Bin Migration page lists; the real structure is read from the
target by discovery). A fake RFC connection answers RFC_READ_TABLE. No SAP system is contacted.
"""
from __future__ import annotations

import csv
import io
import json
from pathlib import Path

import pandas as pd
import pytest

from api.services.migration import ewm_load as ewm
from api.services.migration import sap_reconcile as sr
from sap.ddic import get_dictionary
from sap.ddic_target_rules import generate
from tests.test_sap_load_reconcile import TableRFC as _TableRFC

BUNDLE = Path(__file__).resolve().parent.parent / "sap" / "dictionaries" / "ecc6" / "tables"


class TableRFC(_TableRFC):
    """The P1.5 fake, with the WHERE passed on (the EWM reads select one warehouse)."""

    def read_table_full(self, table, fields, key_fields, where=None, max_rows=0, **kw):
        return self.read_table(table, fields, where or "")


def _f(name: str, type_: str, length: int, desc: str, key: bool = False, dec: int = 0) -> dict:
    return {"name": name, "key": key, "type": type_, "length": length, "decimals": dec, "description": desc}


def _dictionary():
    """The bundle with the target's live read of the two structures (synthetic, see the module docstring)."""
    live = {
        ewm.BIN_STRUCTURE: {"category": "INTTAB", "fields": [
            _f("MANDT", "CLNT", 3, "Client"), _f("LGNUM", "CHAR", 4, "Warehouse Number"),
            _f("LGTYP", "CHAR", 4, "Storage Type"), _f("LGPLA", "CHAR", 18, "Storage Bin"),
            _f("LGBER", "CHAR", 4, "Storage Section"), _f("SKZUA", "CHAR", 1, "Putaway block"),
            _f("MAX_WEIGHT", "QUAN", 15, "Load capacity", dec=3), _f("UNIT_W", "UNIT", 3, "Weight unit"),
            _f("MAX_CAPA", "QUAN", 15, "Total capacity", dec=3), _f("X_CORD", "DEC", 10, "X co-ordinate", dec=3)]},
        ewm.SORT_STRUCTURE: {"category": "INTTAB", "fields": [
            _f("MANDT", "CLNT", 3, "Client"), _f("LGNUM", "CHAR", 4, "Warehouse Number"),
            _f("LGPLA", "CHAR", 18, "Storage Bin"), _f("ACT_TYPE", "CHAR", 4, "Activity"),
            _f("AAREA", "CHAR", 4, "Activity Area"), _f("LGTYP", "CHAR", 4, "Storage Type"),
            _f("LGBER", "CHAR", 4, "Storage Section"), _f("SRT_NR", "NUMC", 10, "Sort sequence")]},
    }
    return get_dictionary("ecc6").overlay(live)


LAGP_SRC = pd.DataFrame([
    {"LGNUM": "W01", "LGTYP": "001", "LGPLA": "01-01-01", "LGBER": "001", "SKZUA": "", "LGEWI": "1000",
     "GEWEI": "KG", "LKAPV": "50", "XCORD": "1.5", "SORLP": "000010", "REIHF": "A1B2", "SPGRU": "X"},
    {"LGNUM": "W01", "LGTYP": "001", "LGPLA": "01-01-02", "LGBER": "001", "SKZUA": "X", "LGEWI": "900",
     "GEWEI": "KG", "LKAPV": "40", "XCORD": "2.5", "SORLP": "000020", "REIHF": "000005", "SPGRU": ""},
])


# ── P3.1: objects and order ──────────────────────────────────────────────────


def test_cockpit_objects_load_in_sap_documented_waves():
    got = ewm.order()
    w = got["wave"]
    assert w["storage_bin"] == 1 and w["warehouse_product"] == 1
    assert w["bin_sorting"] == w["fixed_bin"] == w["stock"] == 2  # each needs the bins first ([MG] 6.3, 6.4, 6.6)
    assert got["order"].index("storage_bin") < got["order"].index("stock")
    assert any("Batches" == n for n in got["prerequisites"]["stock"])
    assert all(e["via"] for e in got["edges"])


def test_a_file_upload_stands_in_for_its_cockpit_object():
    got = ewm.order(["sbup", "srtup", "stock"])
    assert got["wave"] == {"sbup": 1, "srtup": 2, "stock": 2}  # the stock waits for the bins the upload brought
    got = ewm.order(["bin_sorting"])  # the bins were not chosen: a prerequisite, not an edge
    assert got["wave"] == {"bin_sorting": 1}
    assert any("Warehouse storage bin" in n for n in got["prerequisites"]["bin_sorting"])
    with pytest.raises(ValueError):
        ewm.order(["not_an_object"])


# ── names checked against the dictionary ─────────────────────────────────────


def test_every_table_and_field_named_is_in_the_ddic_bundle():
    d = get_dictionary("ecc6")
    for t, fields in ((ewm.LAGP, ["LGNUM", "LGPLA", "LGTYP"]),
                      (ewm.AQUA, ["LGNUM", "LGPLA", "MATID", "CHARG", "QUAN", "UNIT"])):
        assert d.table(t) is not None, t
        assert all(d.field(t, f) for f in fields), t
    lagp = d.table("LAGP")
    assert set(ewm.BIN_FROM_LAGP.values()) | {"SORLP", "REIHF"} <= set(lagp.fields)
    lqua = d.table("LQUA")
    assert {"LGPLA", "MATNR", "CHARG", "GESME", "MEINS"} <= set(lqua.fields)
    # the upload structures (and /SCWM/LAGPS) are not in the bundle: discovery reads them from the target
    for s in ewm.FILE_STRUCTURES:
        assert d.table(s) is None and not (BUNDLE / (s.replace("/", "_") + ".json")).exists()


def test_discovery_reads_the_upload_structures_for_an_ewm_target():
    src = (Path(__file__).resolve().parent.parent / "workers" / "tasks" / "run_discovery.py").read_text()
    assert "FILE_STRUCTURES" in src and 'system_type == "ewm"' in src


def test_no_layout_without_the_targets_ddic():
    with pytest.raises(ewm.EwmFileError, match="discovery"):
        ewm.file_sheet(get_dictionary("ecc6"), "bins")


# ── P3.2: the upload files ───────────────────────────────────────────────────


def test_bin_prefill_follows_sap_field_table_and_replaces_the_warehouse():
    rows = ewm.prefill_bins(LAGP_SRC, lgnum="EW01")
    assert rows[0]["LGNUM"] == "EW01" and rows[0]["MAX_WEIGHT"] == "1000" and rows[0]["UNIT_W"] == "KG"
    assert rows[0]["X_CORD"] == "1.5" and "SPGRU" not in rows[0] and "LGEWI" not in rows[0]


def test_sortation_takes_sorlp_or_reihf_by_process_category():
    got = ewm.prefill_sortation(LAGP_SRC, {"PTWY": "8", "PICK": "2"}, lgnum="EW01")
    by = {(r["LGPLA"], r["ACT_TYPE"]): r for r in got["rows"]}
    assert by[("01-01-01", "PTWY")]["SRT_NR"] == "10" and by[("01-01-01", "PTWY")]["AAREA"] == "001"
    assert by[("01-01-01", "PICK")]["SRT_NR"] == ""  # A1B2: alphanumeric, EWM takes numbers only
    assert by[("01-01-02", "PICK")]["SRT_NR"] == "5"
    assert got["alphanumeric"] == 1 and len(got["rows"]) == 4


def test_template_round_trips_to_a_checked_semicolon_file():
    d = _dictionary()
    data, summary = ewm.build_file_template(d, "bins", ewm.prefill_bins(LAGP_SRC, "EW01"),
                                            marker={"version_id": "run-1"})
    sheet = summary["sheets"][ewm.BIN_STRUCTURE]
    assert sheet["prefilled"] == 2 and sheet["columns"] == 9  # the client is not a column
    kind, df, marker = ewm.filled(data)
    assert kind == "bins" and marker["version_id"] == "run-1" and len(df) == 2

    rules = generate(d, {ewm.LAGP: "ewm", ewm.BIN_STRUCTURE: "ewm"}, curated={})["rules"]
    ok = ewm.dry_run(d, "bins", df, rules)
    assert ok["errors"] == 0 and ok["rows"] == 2 and ok["rules"] > 0
    bad = df.copy()
    bad.loc[0, "LGPLA"] = "X" * 30  # longer than CHAR 18
    assert ewm.dry_run(d, "bins", bad, rules)["errors"] == 1

    text = ewm.to_csv(d, "bins", df).decode("utf-8")
    lines = list(csv.reader(io.StringIO(text), delimiter=";"))
    assert lines[0][:4] == ["Client", "Warehouse Number", "Storage Type", "Storage Bin"]  # header, ignored by SAP
    assert len(lines) == 3 and all(len(r) == 10 for r in lines)  # every structure field, in DDIC order
    assert lines[1][:4] == ["", "EW01", "001", "01-01-01"]


def test_a_value_with_the_separator_is_refused():
    d = _dictionary()
    with pytest.raises(ewm.EwmFileError) as e:
        ewm.to_csv(d, "sortation", pd.DataFrame([{"LGPLA": "A;B"}]))
    assert e.value.cells == [{"row": 1, "field": "LGPLA", "reason": "holds a semicolon, a quote or a line break"}]


def test_a_cockpit_collection_workbook_is_not_an_upload_workbook():
    from api.services.migration import cockpit_templates as ct
    from api.services.migration.workbook import Column, Sheet

    data, _ = ct.build([Sheet("S", "grid", [Column(header="A", id="A", pos=0)])], get_dictionary("ecc6"),
                       marker={"version_id": "run-1"})
    with pytest.raises(ewm.EwmFileError):
        ewm.filled(data)


# ── P3.3: reconciliation by bin and quant ────────────────────────────────────


def test_bins_reconcile_per_bin_and_storage_type():
    conn = TableRFC({ewm.LAGP: [
        {"LGNUM": "EW01", "LGPLA": "01-01-01", "LGTYP": "001", "LGBER": "001"},
        {"LGNUM": "EW01", "LGPLA": "01-01-03", "LGTYP": "001", "LGBER": "002"},
        {"LGNUM": "EW02", "LGPLA": "01-01-02", "LGTYP": "001", "LGBER": "001"}]})
    exp = pd.DataFrame(ewm.prefill_bins(LAGP_SRC, "EW01"))
    exp.loc[0, "LGBER"] = "009"
    out = sr.reconcile_bins(conn, "EW01", exp, ["LGBER"])
    assert conn.reads == [(ewm.LAGP, "LGNUM = 'EW01'")]
    s = out["summary"]
    assert (s["records"], s["found"], s["missing"]) == (2, 1, 1)
    assert s["by_storage_type"] == {"001": {"expected": 2, "found": 1, "missing": 1, "extra": 1}}
    assert out["records"][0]["diff_fields"] == ["LGBER"]
    assert sr.counts(out)["reasons"] == [sr.EWM_UPLOAD] and sr.counts(out)["items"] == 0


def test_quants_reconcile_counts_and_quantities_per_bin_product_and_batch():
    aqua = [{"LGNUM": "EW01", "LGPLA": "B1", "MATID": "G1", "CHARG": "C1", "QUAN": "4.000", "UNIT": "EA"},
            {"LGNUM": "EW01", "LGPLA": "B1", "MATID": "G1", "CHARG": "C1", "QUAN": "6.000", "UNIT": "EA"},
            {"LGNUM": "EW01", "LGPLA": "B2", "MATID": "G2", "CHARG": "", "QUAN": "3.000", "UNIT": "EA"}]
    lqua = pd.DataFrame([{"LGPLA": "B1", "MATNR": "000000000000000042", "CHARG": "C1", "GESME": "10", "MEINS": "EA"},
                         {"LGPLA": "B2", "MATNR": "43", "CHARG": "", "GESME": "5", "MEINS": "EA"}])
    exp = ewm.expected_quants(lqua)
    out = sr.reconcile_quants(TableRFC({ewm.AQUA: aqua}), "EW01", exp, {"G1": "42", "G2": "43"})
    rows = {r["record_key"]: r for r in out["records"]}
    b1 = rows["LGPLA=B1|MATNR=42|CHARG=C1|UNIT=EA"]
    assert b1["found"] and b1["diff_fields"] == ["QUANTS"] and b1["found_qty"] == 10.0  # 1 quant loaded as 2
    assert rows["LGPLA=B2|MATNR=43|CHARG=|UNIT=EA"]["diff_fields"] == ["QUAN"]
    assert out["summary"]["bins_with_diffs"] == 2 and out["summary"]["expected_qty"] == 15.0
    # without the product map: per bin, batch and unit, and the gap said
    out = sr.reconcile_quants(TableRFC({ewm.AQUA: aqua}), "EW01", exp)
    assert out["records"][0]["record_key"] == "LGPLA=B1|CHARG=C1|UNIT=EA"
    assert sr.PRODUCT_GAP in out["undo"]["notes"]
    json.dumps(out)


# ── routes ───────────────────────────────────────────────────────────────────


def test_objects_route_serves_the_order_and_refuses_an_unknown_object(monkeypatch):
    from tests.test_rbac_sensitive_routes import TENANT_A, _app

    client = _app(monkeypatch, [TENANT_A])
    r = client.get("/api/v1/migration/ewm/objects", params={"chosen": ["sbup", "stock"]},
                   headers={"X-User-Role": "viewer"})
    assert r.status_code == 200, r.text
    assert r.json()["wave"] == {"sbup": 1, "stock": 2}
    r = client.get("/api/v1/migration/ewm/objects", params={"chosen": ["nope"]}, headers={"X-User-Role": "viewer"})
    assert r.status_code == 422
