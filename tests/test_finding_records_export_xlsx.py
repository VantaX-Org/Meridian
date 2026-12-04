"""Finding records export (T9): /versions/{version_id}/findings/{check_id}/records/export.

No DB fixture — checks the endpoint signature only.
"""

import asyncio
import inspect
import io
import uuid
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import openpyxl

from api.routes.versions import export_finding_records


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


def test_export_finding_records_signature() -> None:
    sig = inspect.signature(export_finding_records)
    assert "format" in sig.parameters
    assert sig.parameters["format"].default.default == "xlsx"
    assert "version_id" in sig.parameters
    assert "check_id" in sig.parameters


def test_export_finding_records_builds_real_workbook(monkeypatch) -> None:
    """I9: build a real workbook through export_finding_records and reload with
    openpyxl — dynamic field-value columns, sheet name, and the cover's
    formula-injection guard on tenant name."""
    version_id = uuid.uuid4()
    record = SimpleNamespace(
        record_key="REC-1",
        grain="header",
        module="material_master",
        field_values={"MATNR": "100-100", "WERKS": "1000"},
        context=None,
    )
    employee = SimpleNamespace(
        record_key="USERID=u1|START_DATE=2024-01-01|SEQ_NUMBER=1", grain="row", module="employee_central",
        field_values={}, context={"employee.status": "A", "employee.country": "BWA"},
    )

    db = AsyncMock()
    db.execute = AsyncMock(side_effect=[
        MagicMock(),  # SET config
        MagicMock(fetchone=lambda: ("S1",)),  # _scope_of
        MagicMock(fetchall=lambda: [record, employee]),  # main select
        MagicMock(all=lambda: []),  # stored context of REC-1: none
        MagicMock(all=lambda: []),  # earlier runs: none
    ])
    tenant = SimpleNamespace(id=uuid.uuid4(), name="=1+1")
    seen: list = []
    monkeypatch.setattr("api.services.fix_sheet.full_records", _fake_full_records(seen))
    monkeypatch.setattr("api.services.fix_sheet.org_lookup", AsyncMock(return_value={}))  # no SAP customising in this run

    response = asyncio.run(
        export_finding_records(version_id=version_id, check_id="MM-001", db=db, tenant=tenant)
    )

    wb = openpyxl.load_workbook(io.BytesIO(response.body))
    assert wb.sheetnames == ["Cover", "Instructions", "Records"]
    ws = wb["Records"]
    headers = [c.value for c in ws[1]]
    assert headers == ["Record key", "Grain", "Module", "Country", "Country source", "Employee status code",
                       "Employee status", "Active?", "Why active or inactive", "Currency", "Currency source", "MATNR", "WERKS", "MARA.MTART (Material type)"]
    assert ws.cell(row=2, column=headers.index("MARA.MTART (Material type)") + 1).value == "HAWA"  # not the rule's field
    assert ws.cell(row=2, column=headers.index("MATNR") + 1).value == "100-100"
    assert ws.cell(row=2, column=headers.index("Country source") + 1).value == "country unknown"
    assert ws.cell(row=2, column=headers.index("Country") + 1).value in (None, "")
    assert ws.cell(row=3, column=headers.index("Employee status") + 1).value == "Active"
    assert ws.cell(row=3, column=headers.index("Country") + 1).value == "BWA"

    cover = wb["Cover"]
    assert cover.cell(row=6, column=2).value.startswith("'=")
