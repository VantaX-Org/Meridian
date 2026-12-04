"""Claim: a steward downloads the fix sheet, fills New value / Decision, uploads it, and the decisions land.

Builds the real workbook with the export's own column spec, fills it with openpyxl, and feeds it to the real
importer (database calls faked), so a header rename on either side fails here.
"""
from __future__ import annotations

import asyncio
import io
import uuid
from typing import Any

import pytest
from fastapi import HTTPException
from openpyxl import Workbook, load_workbook

from api.deps import Tenant
from api.routes import work
from api.services import fix_sheet
from api.services.branded_xlsx import SheetSpec, build_workbook

RUN = str(uuid.uuid4())
ROWS = [
    {"module": "material_master", "record_key": "MATNR=000000000000000001", "check_id": "MARA_001", "field": "MARA.MTART",
     "current_value": "ZZZZ", "suggested_value": "FERT", "valid_values": None, "rule_module": "material_master",
     "name": "Pump", "message": "Bad type", "severity": "high"},
    {"module": "material_master", "record_key": "MATNR=000000000000000002", "check_id": "MARA_002", "field": "MARA.MATKL",
     "current_value": "", "suggested_value": "100", "valid_values": None, "rule_module": "material_master",
     "name": "Valve", "message": "Missing group", "severity": "low"},
    {"module": "material_master", "record_key": "MATNR=000000000000000003", "check_id": "MARA_003", "field": "MARA.MEINS",
     "current_value": "X", "suggested_value": "EA", "valid_values": None, "rule_module": "material_master",
     "name": "Gasket", "message": "Unit", "severity": "low"},
]


def _export() -> bytes:
    cols, rows = work._readable([dict(r) for r in ROWS])
    return build_workbook(tenant_name="T", run_label=None, run_id=RUN, title="Records to fix",
                          sheets=[SheetSpec(title="Fix list", rows=rows, columns=cols)])


def _fill(data: bytes, fills: dict[str, dict[str, str]]) -> bytes:
    wb = load_workbook(io.BytesIO(data))
    ws = wb["Fix list"]
    hdr = next(r for r in ws.iter_rows(min_row=1, max_row=12) if "New value" in [c.value for c in r])
    idx = {c.value: c.column for c in hdr}
    for r in range(hdr[0].row + 1, ws.max_row + 1):
        chk = ws.cell(r, idx["Check"]).value if "Check" in idx else None
        for k, v in fills.get(chk, {}).items():
            ws.cell(r, idx[k]).value = v
    out = io.BytesIO()
    wb.save(out)
    return out.getvalue()


class _Form(dict):
    pass


class _Up:
    def __init__(self, b: bytes) -> None:
        self.b = b

    async def read(self) -> bytes:
        return self.b


class _Req:
    def __init__(self, b: bytes | None) -> None:
        self.b = b

    async def form(self) -> dict[str, Any]:
        return {} if self.b is None else {"file": _Up(self.b)}


SECRET = "tenant-secret"
GROUPS = {"100": "Pumps", "200": "Valves"}  # the material groups MARA_002's finding lists


class _Res:
    def scalar(self) -> str:  # the tenant's signing secret
        return SECRET

    def mappings(self) -> "_Res":
        return self

    def all(self) -> list[dict]:  # row 3 no longer fails
        return [{**r, "scope": None, "valid_values": GROUPS if r["check_id"] == "MARA_002" else None}
                for r in ROWS[:2]]


class _DB:
    committed = False

    async def execute(self, *a: Any, **k: Any) -> _Res:
        return _Res()

    async def commit(self) -> None:
        self.committed = True

    async def rollback(self) -> None:  # pragma: no cover
        pass


@pytest.fixture
def applied(monkeypatch):
    got: list[Any] = []

    class _Sel:
        def version_of(self, _m: str) -> str:
            return RUN

    async def _noop(*_a: Any, **_k: Any) -> None:
        return None

    async def _rows(*_a: Any, **_k: Any) -> _Sel:
        return _Sel()

    async def _apply(body, *_a: Any, **_k: Any) -> dict[str, Any]:
        got.extend(body.items)
        return {"updated": len(body.items), "draft_batch_id": None}

    async def _mails(*_a: Any, **_k: Any) -> list:
        return []

    monkeypatch.setattr(work, "_rls", _noop)
    monkeypatch.setattr(work, "_rows", _rows)
    monkeypatch.setattr(work, "_apply_decisions", _apply)
    monkeypatch.setattr(work, "_tell_owners", _mails)
    monkeypatch.setattr(work, "_dispatch", lambda _m: None)
    return got


def _run(b: bytes | None, db: _DB | None = None) -> dict[str, Any]:
    return asyncio.run(work.import_sheet(_Req(b), None, "run", db or _DB(), Tenant(uuid.uuid4(), "T", []), "admin"))  # type: ignore[arg-type]


def test_export_then_import_round_trips_edits_and_signoffs(applied):
    data = _fill(_export(), {
        "MARA_001": {"New value": "FERT"},
        "MARA_002": {"Decision": "accept risk", "Reason": "legacy"},
        "MARA_003": {"Decision": "fix"},
    })
    out = _run(data)
    assert out["updated"] == 2 and out["rows"] == 2
    by = {i.check_id: i for i in applied}
    assert by["MARA_001"].action == "edit" and by["MARA_001"].value == "FERT"
    assert by["MARA_002"].action == "accept_risk" and by["MARA_002"].note == "legacy"
    assert any("MARA_003" in s and "does not fail" in s for s in out["skipped"])


def test_untouched_export_imports_nothing(applied):
    assert _run(_export())["updated"] == 0 and not applied


def test_signoff_without_reason_is_skipped_not_applied(applied):
    out = _run(_fill(_export(), {"MARA_001": {"Decision": "not an issue"}}))
    assert out["updated"] == 0 and "needs a reason" in out["skipped"][0]


@pytest.mark.parametrize("blob,code", [(None, 400), (b"not a zip", 422)])
def test_bad_uploads_are_refused_with_a_reason(applied, blob, code):
    with pytest.raises(HTTPException) as e:
        _run(blob)
    assert e.value.status_code == code


def test_a_workbook_without_the_fix_columns_says_how_to_get_one(applied):
    wb = Workbook()
    wb.active.append(["a", "b"])
    buf = io.BytesIO()
    wb.save(buf)
    with pytest.raises(HTTPException) as e:
        _run(buf.getvalue())
    assert e.value.status_code == 422 and "export one from Meridian" in e.value.detail


# The smart sheet: stamped with its run, signed rows, locked ids, values checked against the rule's list.

def _smart(key: str = SECRET) -> bytes:
    rows = [dict(r, context_version=RUN, scope="ECC") for r in ROWS]
    cols, items = work._readable(rows, key=key.encode())
    return build_workbook(tenant_name="T", run_label=None, run_id=RUN, title="Records to fix",
                          sheets=[work._fix_sheet_spec("Fix list", cols, items), work._rule_summary(items),
                                  work._stamp_sheet(key.encode(), items, cols, RUN)])


def _edit(data: bytes, fn) -> bytes:
    wb = load_workbook(io.BytesIO(data))
    fn(wb)
    out = io.BytesIO()
    wb.save(out)
    return out.getvalue()


def _header(ws) -> dict[str, int]:
    return {c.value: c.column for c in ws[1]}


def test_smart_sheet_is_locked_highlighted_summarised_and_stamped():
    wb = load_workbook(io.BytesIO(_smart()))
    ws = wb["Fix list"]
    hdr = _header(ws)
    assert ws.freeze_panes == "A2" and ws.protection.sheet
    for h in ("New value", "Decision", "Reason"):
        assert not ws.cell(2, hdr[h]).protection.locked, h
    for h in ("Object", "Record", "Check", "Rule"):
        assert ws.cell(2, hdr[h]).protection.locked, h
    assert ws.cell(2, hdr["Rule"]).value.startswith("MARA_001")
    assert any("<>" in (r.formula or [""])[0] for cf in ws.conditional_formatting for r in cf.rules)
    summary = wb["By rule"]
    assert [c.value for c in summary[1]] == ["Rule", "Rule text", "Severity", "Rows"]
    assert summary.cell(2, 3).value == "high"  # most severe first
    assert wb["_meridian"].sheet_state == "hidden"
    meta, err = fix_sheet.read_stamp(SECRET.encode(), wb)
    assert err is None and meta["runs"] == {"material_master": RUN} and meta["systems"] == ["ECC"]


def test_smart_round_trip_counts_applied_skipped_rejected(applied):
    out = _run(_fill(_smart(), {
        "MARA_001": {"New value": "FERT"},  # no list known for the field: taken as typed
        "MARA_002": {"New value": "999"},   # not one of the listed material groups
        "MARA_003": {"Decision": "fix"},    # no longer fails in the run
    }))
    assert out["counts"] == {"applied": 1, "skipped": 1, "rejected": 1, "warned": 0}
    assert [i.check_id for i in applied] == ["MARA_001"]
    assert out["rejected"][0].startswith("Fix list row 3: '999' is not an allowed value")
    assert "does not fail" in out["skipped"][0]


def test_listed_and_suggested_values_are_accepted(applied):
    out = _run(_fill(_smart(), {"MARA_002": {"New value": "200"}, "MARA_001": {"Decision": "fix"}}))
    assert out["counts"] == {"applied": 2, "skipped": 0, "rejected": 0, "warned": 0}
    out = _run(_fill(_smart(), {"MARA_002": {"New value": "100"}}))  # the suggestion itself
    assert out["counts"]["applied"] == 1


class _ScopedRes(_Res):
    def all(self) -> list[dict]:  # MARA_001 now reads its value list from the system's SAP options
        return [{**r, "scope": "sys-1" if r["check_id"] == "MARA_001" else None} for r in super().all()]


class _ScopedDB(_DB):
    async def execute(self, *a: Any, **k: Any) -> _Res:
        return _ScopedRes()


TYPES = [{"value": "FERT", "label": "Finished"}, {"value": "ROH", "label": "Raw"}]


@pytest.mark.parametrize("source", ["domain", "live"])
def test_value_outside_an_authoritative_sap_list_is_rejected(applied, monkeypatch, source):
    async def opts(*_a: Any, with_source: bool = False, **_k: Any):
        return (TYPES, source) if with_source else TYPES

    monkeypatch.setattr(work, "_sap_options", opts)
    out = _run(_fill(_smart(), {"MARA_001": {"New value": "ZFRT"}}), _ScopedDB())
    assert out["counts"] == {"applied": 0, "skipped": 0, "rejected": 1, "warned": 0}
    assert out["warnings"] == [] and "is not an allowed value" in out["rejected"][0]


def test_value_outside_only_the_sap_baseline_is_applied_with_a_warning(applied, monkeypatch):
    async def opts(*_a: Any, with_source: bool = False, **_k: Any):
        return (TYPES, "baseline") if with_source else TYPES

    monkeypatch.setattr(work, "_sap_options", opts)
    out = _run(_fill(_smart(), {"MARA_001": {"New value": "ZFRT"}, "MARA_002": {"New value": "999"}}), _ScopedDB())
    # the baseline is SAP standard, not the target system: a customer type like ZFRT may exist there
    assert out["counts"] == {"applied": 1, "skipped": 0, "rejected": 1, "warned": 1}
    assert [i.check_id for i in applied] == ["MARA_001"] and applied[0].value == "ZFRT"
    field = fix_sheet.field_label("MARA.MTART") or "MARA.MTART"
    assert out["warnings"][0].endswith(f"Not in the standard SAP list for {field}; check it exists in the target system")
    assert "999" in out["rejected"][0]  # the rule's own list still refuses


def test_value_check_verdicts():
    assert fix_sheet.value_check("X", None, None) == "ok"  # no list known
    assert fix_sheet.value_check("FERT", TYPES, None, authoritative=False) == "ok"
    assert fix_sheet.value_check("ZFRT", TYPES, "ZFRT") == "ok"  # the suggestion
    assert fix_sheet.value_check("ZFRT", TYPES, None) == "reject"
    assert fix_sheet.value_check("ZFRT", TYPES, None, authoritative=False) == "warn"


def test_edited_key_is_rejected_by_its_row_check(applied):
    def tamper(wb):
        ws = wb["Fix list"]
        ws.cell(2, _header(ws)["Record"]).value = "MATNR=000000000000000009"
        ws.cell(2, _header(ws)["New value"]).value = "FERT"
    out = _run(_edit(_smart(), tamper))
    assert out["counts"] == {"applied": 0, "skipped": 0, "rejected": 1, "warned": 0} and not applied
    assert "grey key columns" in out["rejected"][0]


def test_sheet_from_another_run_is_refused(applied, monkeypatch):
    class _Other:
        def version_of(self, _m: str) -> str:
            return str(uuid.uuid4())

    async def _rows(*_a: Any, **_k: Any) -> _Other:
        return _Other()

    monkeypatch.setattr(work, "_rows", _rows)
    with pytest.raises(HTTPException) as e:
        _run(_fill(_smart(), {"MARA_001": {"New value": "FERT"}}))
    assert e.value.status_code == 409 and "another run" in e.value.detail and not applied


def test_edited_stamp_or_another_tenants_sheet_is_refused(applied):
    def tamper(wb):
        for row in wb["_meridian"].iter_rows(min_row=2):
            if row[0].value == "runs":
                row[1].value = '{"material_master": "%s"}' % uuid.uuid4()
    for data in (_edit(_smart(), tamper), _smart(key="another-tenant")):
        with pytest.raises(HTTPException) as e:
            _run(data)
        assert e.value.status_code == 422 and "stamp does not match" in e.value.detail
    assert not applied


def test_moved_import_column_is_refused(applied):
    def drop(wb):
        ws = wb["Fix list"]
        ws.delete_cols(_header(ws)["Reason"])
    with pytest.raises(HTTPException) as e:
        _run(_edit(_smart(), drop))
    assert e.value.status_code == 422 and "import columns" in e.value.detail


# A steward types the new value into the failing field's own record column (MARA.MTART) instead of New value.

def _with_records(data: bytes, fills: dict[str, dict[str, str]]) -> bytes:
    wb = load_workbook(io.BytesIO(data))
    ws = wb["Fix list"]
    idx = {c.value: c.column for c in ws[1]}
    for f in ("MARA.MTART", "MARA.MATKL"):
        col = ws.max_column + 1
        ws.cell(1, col).value = fix_sheet.record_field_header(f)
        idx[f] = col
    for r in range(2, ws.max_row + 1):
        row = next(x for x in ROWS if x["check_id"] == ws.cell(r, idx["Check"]).value)
        ws.cell(r, idx["MARA.MTART"]).value = "ZZZZ" if row["check_id"] == "MARA_001" else "FERT"
        for k, v in fills.get(row["check_id"], {}).items():
            ws.cell(r, idx[k]).value = v
    out = io.BytesIO()
    wb.save(out)
    return out.getvalue()


def test_value_typed_in_the_record_column_is_imported_as_the_edit(applied):
    out = _run(_with_records(_export(), {"MARA_001": {"MARA.MTART": "FERT"}}))
    assert out["updated"] == 1 and [(i.check_id, i.action, i.value) for i in applied] == [("MARA_001", "edit", "FERT")]
    assert any("MARA.MTART column" in w for w in out["warnings"])


def test_unchanged_record_columns_import_nothing(applied):
    out = _run(_with_records(_export(), {}))
    assert out["updated"] == 0 and not applied and not out["skipped"]


def test_record_field_header_round_trips():
    assert fix_sheet.record_field_of(fix_sheet.record_field_header("COMPINFO.CURRENCY")) == "COMPINFO.CURRENCY"
    assert fix_sheet.record_field_of("New value") is None
