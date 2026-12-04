"""Migration gap findings export: xlsx branch re-routed through branded_xlsx (T8).

No DB fixture — just checks the endpoint still accepts format=csv|xlsx.
"""

import asyncio
import inspect
import io
import uuid
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import openpyxl

import api.routes.migration as migration_module
from api.routes.migration import export_findings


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
    sig = inspect.signature(export_findings)
    assert "format" in sig.parameters
    assert sig.parameters["format"].default.default == "xlsx"


def test_export_findings_builds_real_workbook(monkeypatch) -> None:
    """I9: build a real workbook through export_findings and reload with
    openpyxl — sheet/column names, and the cover's formula-injection guard on
    tenant name. The route streams via _stream(), so capture its bytes argument
    directly instead of unwrapping the StreamingResponse."""
    row = MagicMock()
    row._mapping = {
        "module": "material_master",
        "source_table": "MARA",
        "record_key": "100-100",
        "source_field": "MATKL",
        "source_value": "OLD",
        "dest_table": "I_PRODUCT",
        "target_field": "ProductGroup",
        "target_value": None,
        "gap_type": "missing_mapping",
        "severity": "high",
        "detail": "No mapping found",
        "provenance": "rule:MM-GAP-1",
        "grounded": True,
    }

    db = AsyncMock()
    db.execute = AsyncMock(side_effect=[
        MagicMock(),  # _set_rls
        MagicMock(fetchall=lambda: [row]),
        MagicMock(scalar=lambda: uuid.uuid4()),  # the run's source analysis version
        MagicMock(all=lambda: [("100-100", {"MARA.COUNTRY": "ZAF"})]),  # stored record contexts
    ])
    tenant = SimpleNamespace(id=uuid.uuid4(), name="=1+1")
    seen: list = []
    monkeypatch.setattr("api.services.fix_sheet.full_records", _fake_full_records(seen))
    monkeypatch.setattr("api.services.fix_sheet.org_lookup", AsyncMock(return_value={}))  # no SAP customising in this run

    captured = {}

    def fake_stream(data: bytes, media_type: str, filename: str):
        captured["data"] = data
        return data

    original = migration_module._stream
    migration_module._stream = fake_stream
    try:
        asyncio.run(export_findings(run_id=uuid.uuid4(), db=db, tenant=tenant))
    finally:
        migration_module._stream = original

    wb = openpyxl.load_workbook(io.BytesIO(captured["data"]))
    assert wb.sheetnames == ["Cover", "Instructions", "Gap findings"]
    ws = wb["Gap findings"]
    headers = [c.value for c in ws[1]]
    assert headers == [
        "module", "source_table", "record_key", "Country", "Country source", "Employee status code",
        "Employee status", "Active?", "Why active or inactive", "Currency", "Currency source", "source_field", "source_value", "dest_table",
        "target_field", "target_value", "gap_type", "severity", "detail", "provenance", "grounded", "MARA.MTART (Material type)",
    ]
    assert ws.cell(row=2, column=headers.index("MARA.MTART (Material type)") + 1).value == "HAWA"
    assert ws.cell(row=2, column=headers.index("Country") + 1).value == "ZAF"
    assert ws.cell(row=2, column=headers.index("record_key") + 1).value == "100-100"

    cover = wb["Cover"]
    assert cover.cell(row=6, column=2).value.startswith("'=")
