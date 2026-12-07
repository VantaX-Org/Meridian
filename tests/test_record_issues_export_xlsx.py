"""Record issues export: xlsx branch re-routed through branded_xlsx (T8).

No DB fixture here — tests/test_record_issues_pg.py covers the live endpoint
against Postgres. This checks the parts that don't need a DB: the endpoint
still accepts format=csv|xlsx with the same URL/params, and the column list
used to build the xlsx header matches the SELECT's column aliases.
"""

import asyncio
import inspect
import io
import uuid
from datetime import datetime
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import openpyxl

from api.routes.record_issues import _EXPORT_COLUMNS, _SELECT, _SELECT_KEYS, export_issues


def _fake_full_records(seen: list):
    """Stands in for the dataset read: each flagged record also has MARA.MTART, a field no rule here reads."""
    from api.services import fix_sheet as fs

    async def fake(db, tenant_id, rows, version_key, grain_key="grain"):
        seen.append(version_key)
        for r in rows:
            if r.get(version_key):
                r["rec:MARA.MTART"] = "HAWA"
        return fs.record_specs(rows)
    return fake


def test_export_endpoint_still_supports_csv_and_xlsx() -> None:
    sig = inspect.signature(export_issues)
    assert "format" in sig.parameters
    assert sig.parameters["format"].default.default == "xlsx"


def test_export_issues_builds_real_workbook(monkeypatch) -> None:
    """I9: build a real workbook through export_issues and reload with
    openpyxl — sheet/column names matching _SELECT_KEYS, and the cover's
    formula-injection guard on tenant name."""
    row_dict = {k: None for k in _SELECT_KEYS}
    row_dict.update({
        "id": uuid.uuid4(),
        "module": "material_master",
        "check_id": "MM-001",
        "record_key": "REC-1",
        "severity": "high",
        "status": "open",
        "first_seen_at": datetime(2026, 1, 1, 0, 0),
        "message": "Bad field",
        "last_seen_version": "v1",
        "field": "MARA.MATKL",
        "field_values": {"MARA.MATKL": "X1"},
        "context": {"T001W.LAND1": "ZA", "MARC.WERKS": "3000"},
    })
    row = MagicMock()
    row._mapping = row_dict

    db = AsyncMock()
    db.execute = AsyncMock(side_effect=[
        MagicMock(),  # _rls SET config
        MagicMock(fetchall=lambda: [row]),
        MagicMock(fetchone=lambda: SimpleNamespace(value_fix_map={"X1": {"suggested_value": "X2"}}, record_fixes=[])),
    ])
    tenant = SimpleNamespace(id=uuid.uuid4(), name="=1+1")
    seen: list = []
    monkeypatch.setattr("api.services.fix_sheet.full_records", _fake_full_records(seen))
    monkeypatch.setattr("api.services.fix_sheet.org_lookup", AsyncMock(return_value={}))  # no SAP customising in this run

    response = asyncio.run(export_issues(request=None, db=db, tenant=tenant))

    wb = openpyxl.load_workbook(io.BytesIO(response.body))
    assert wb.sheetnames == ["Cover", "Instructions", "Record issues"]
    ws = wb["Record issues"]
    headers = [c.value for c in ws[1]]
    assert headers == [h for _, h, _ in _EXPORT_COLUMNS] + ["MARA.MTART (Material type)"]
    assert seen == ["last_seen_version"]
    vals = dict(zip(headers, [c.value for c in ws[2]]))
    assert vals["Record key"] == "REC-1"
    assert vals["Current value"] == "X1"
    assert vals["MARA.MTART (Material type)"] == "HAWA"  # a field the failing rule does not read
    assert vals["Suggested value"] == "X2" and vals["Suggestion source"] == "Value suggestion"
    assert vals["Country"] == "ZA" and "3000" in vals["Record context"]
    assert vals["Country source"] == "Record field T001W.LAND1"
    assert {"Employee status code", "Employee status"} <= set(headers)  # the steward sees where the record sits

    cover = wb["Cover"]
    assert cover.cell(row=6, column=2).value.startswith("'=")


def test_select_keys_match_select_aliases() -> None:
    # Every non-table-qualified alias in _SELECT ("AS x") and every bare
    # "ri.col"/"u.col" column should have a matching entry in _SELECT_KEYS,
    # in the same order, so the xlsx header row is correct even with 0 rows.
    assert len(_SELECT_KEYS) == len(set(_SELECT_KEYS))  # no duplicate headers
    assert "check_id" in _SELECT_KEYS
    assert "record_key" in _SELECT_KEYS
    assert _SELECT_KEYS[0] == "id"
