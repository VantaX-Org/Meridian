"""Exception workbooks carry every extracted field of each flagged record, not only the field the rule failed on."""

import asyncio
import io

import pandas as pd
import pyarrow as pa
import pyarrow.parquet as pq
from openpyxl import load_workbook

from api.services import fix_sheet as fs
import workers.dataset as ds


def _parquet(df: pd.DataFrame, row_group_size: int = 2) -> bytes:
    buf = io.BytesIO()
    pq.write_table(pa.Table.from_pandas(df, preserve_index=False), buf, row_group_size=row_group_size)
    return buf.getvalue()


MARA = pd.DataFrame({
    "MARA.MATNR": ["M1", "M2", "M3", "M4", "M5"],
    "MARA.MTART": ["FERT", "HAWA", "ROH", "DIEN", "FERT"],
    "MARA.MATKL": ["A", "", "B", "C", "D"],
    "MARA.MEINS": ["EA", "KG", "EA", "EA", "PC"],
})


def _patch(monkeypatch, objects: dict[str, bytes]):
    monkeypatch.setattr(ds, "_client", lambda: None)
    monkeypatch.setattr(ds, "_read", lambda client, bucket, name: objects[name])


def test_read_records_returns_every_column_of_the_record_in_extract_order(monkeypatch):
    _patch(monkeypatch, {"run/MARA.parquet": _parquet(MARA)})
    columns, found = fs.read_records("run/", {"MARA": {"MATNR=M2", "MATNR=M5", "MATNR=NOPE"}})
    assert columns["MARA"] == list(MARA.columns)
    # MARA.MTART and MARA.MEINS play no part in a MATKL rule, and are still there
    assert found[("MARA", "MATNR=M2")] == {"MARA.MATNR": "M2", "MARA.MTART": "HAWA", "MARA.MATKL": "",
                                          "MARA.MEINS": "KG"}
    assert found[("MARA", "MATNR=M5")]["MARA.MTART"] == "FERT"  # last row group
    assert ("MARA", "MATNR=NOPE") not in found


def test_read_records_flat_file_and_row_keys(monkeypatch):
    flat = MARA.assign(**{"MARC.WERKS": ["1000"] * 5})
    _patch(monkeypatch, {"upload.parquet": _parquet(flat)})
    columns, found = fs.read_records("upload.parquet", {"MARA": {"row:3"}})
    assert columns["MARA"] == list(MARA.columns)  # another table's columns stay out
    assert found[("MARA", "row:3")]["MARA.MEINS"] == "EA"


class _Result:
    def __init__(self, rows=None, scalar=None):
        self._rows, self._scalar = rows or [], scalar

    def scalar(self):
        return self._scalar

    def all(self):
        return self._rows


class _DB:
    async def execute(self, stmt, params):
        if "analysis_versions" in str(stmt):
            assert params["t"] == "t1"  # tenant scoped
            return _Result(scalar="run/")
        return _Result(rows=[("MATNR=M2", "MARA")])  # grain the run flagged the record at


def test_full_records_adds_rec_columns_with_described_headers(monkeypatch):
    _patch(monkeypatch, {"run/MARA.parquet": _parquet(MARA)})
    monkeypatch.setattr(fs, "field_label", lambda c: "Material type" if c == "MARA.MTART" else c)
    rows = [{"record_key": "MATNR=M2", "check_id": "MM_MATKL", "_v": "v1"},
            {"record_key": "MATNR=GONE", "check_id": "MM_MATKL", "_v": "v1"}]
    specs = asyncio.run(fs.full_records(_DB(), "t1", rows, "_v"))
    assert [s.key for s in specs] == ["rec:" + c for c in MARA.columns]
    assert [s.header for s in specs][1] == "MARA.MTART (Material type)"
    assert rows[0]["rec:MARA.MTART"] == "HAWA" and rows[0]["rec:MARA.MEINS"] == "KG"
    assert not any(k.startswith("rec:") for k in rows[1])  # not in the dataset: the row stays, own columns only


def test_cleaning_changes_sheet_carries_the_full_record():
    from api.services.export_engine import ExportEngine

    changes = [{"record_key": "MATNR=M2", "object_type": "material_master", "field": "MARA.MATKL",
                "current_value": "", "suggested_value": "A", "rec:MARA.MTART": "HAWA"}]
    specs = fs.record_specs(changes)
    data = ExportEngine().export_xlsx_multi({}, changes=changes, change_columns=specs)
    ws = load_workbook(io.BytesIO(data))["Changes"]
    cells = [str(c.value) for row in ws.iter_rows() for c in row if c.value is not None]
    assert "HAWA" in cells
    assert any(c.startswith("MARA.MTART") for c in cells)
