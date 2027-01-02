"""The upload zip guard (api/services/zip_guard.py) on crafted archives, at each route family that opens an uploaded
workbook or zip, and an inventory that fails when a module opens one without the guard."""
from __future__ import annotations

import ast
import base64
import io
import os
import uuid
import zipfile
from pathlib import Path

import pytest
from fastapi import HTTPException
from openpyxl import Workbook

from api.services import zip_guard
from api.services.zip_guard import ZipRejected

ROOT = Path(__file__).resolve().parent.parent
MB = 1024 * 1024


def _xlsx() -> bytes:
    wb = Workbook()
    wb.active.append(["rule_yaml", "module"])
    wb.active.append(["id: X", "fi_gl"])
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


def _zip(entries: dict[str, bytes], method: int = zipfile.ZIP_DEFLATED) -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", method) as z:
        for n, b in entries.items():
            z.writestr(zipfile.ZipInfo(n), b, compress_type=method)
    return buf.getvalue()


def _refused(data: bytes, status: int, **kw: object) -> str:
    with pytest.raises(ZipRejected) as e:
        zip_guard.check(data, **kw)  # type: ignore[arg-type]
    assert e.value.status == status, str(e.value)
    return str(e.value)


def test_a_real_workbook_passes() -> None:
    zip_guard.check(_xlsx())


def test_a_ratio_bomb_is_refused_before_unpacking() -> None:
    assert "bomb" in _refused(_zip({"xl/worksheets/sheet1.xml": b"\0" * (20 * MB)}), 413)


def test_a_bomb_spread_over_many_small_parts_is_refused_by_the_overall_ratio(monkeypatch: pytest.MonkeyPatch) -> None:
    # each part under the 1 MB floor, together far over it
    data = _zip({f"xl/p{i}.xml": b"\0" * (900 * 1024) for i in range(30)})
    assert "bomb" in _refused(data, 413)


def test_too_much_in_all_is_refused(monkeypatch: pytest.MonkeyPatch) -> None:
    from api.config import settings

    monkeypatch.setattr(settings, "upload_zip_max_unpacked_mb", 1)
    assert _refused(_zip({"a.xml": os.urandom(2 * MB)}), 413) == zip_guard.TOO_LARGE


def test_too_many_entries_are_refused(monkeypatch: pytest.MonkeyPatch) -> None:
    from api.config import settings

    monkeypatch.setattr(settings, "upload_zip_max_entries", 5)
    assert "parts" in _refused(_zip({f"p{i}.xml": b"x" for i in range(6)}), 413)


@pytest.mark.parametrize("name", ["../evil.xml", "xl/../../evil.xml", "/etc/passwd", "C:/x.xml", "xl\\x.xml"])
def test_unsafe_entry_names_are_refused(name: str) -> None:
    assert "unsafe path" in _refused(_zip({name: b"x"}), 422)


@pytest.mark.parametrize("name,body", [("inner.zip", b"x"), ("xl/media/image1.png", b"PK\x03\x04rest"),
                                       ("data.gz", b"\x1f\x8bxx")])
def test_a_nested_archive_is_refused(name: str, body: bytes) -> None:
    assert "another archive" in _refused(_zip({name: body}), 422)


def test_nested_archives_pass_where_the_caller_allows_them_and_in_ooxml_embeddings() -> None:
    inner = _xlsx()
    zip_guard.check(_zip({"a/book.xlsx": inner}), allow_nested=True)
    zip_guard.check(_zip({"xl/embeddings/Microsoft_Excel_Worksheet.xlsx": inner, "xl/workbook.xml": b"<x/>"}))
    # traversal and bombs are refused even where nesting is allowed
    _refused(_zip({"../a.xlsx": inner}), 422, allow_nested=True)


def test_a_non_zip_is_refused_and_check_if_zip_lets_other_formats_pass() -> None:
    assert "not a valid zip" in _refused(b"not a zip at all", 422)
    zip_guard.check_if_zip(b"a,b\n1,2\n")  # a CSV is not this guard's business
    with pytest.raises(ZipRejected):
        zip_guard.check_if_zip(_zip({"../x": b"x"}))


def test_a_shared_budget_counts_an_archive_and_its_members() -> None:
    left = [10]
    with pytest.raises(ZipRejected):
        zip_guard.check(_zip({"a.xml": b"x" * 11}), budget=left)


# ── each route family ───────────────────────────────────────────────────────────────────────────────────────────

_BOMB = _zip({"xl/workbook.xml": b"<x/>", "xl/worksheets/sheet1.xml": b"\0" * (20 * MB)})
_TRAVERSAL = _zip({"xl/workbook.xml": b"<x/>", "../../evil.xml": b"x"})


def test_data_upload_refuses_a_bomb_and_an_xls_named_zip() -> None:
    from api.routes.upload import _read_frame

    for data, ext, status in ((_BOMB, "xlsx", 413), (_TRAVERSAL, "xlsx", 422), (_BOMB, "xls", 413),
                              (b"plain", "xlsx", 422)):
        with pytest.raises(HTTPException) as e:
            _read_frame(data, ext)
        assert e.value.status_code == status


def test_rules_bulk_import_refuses_a_bomb() -> None:
    from api.routes.admin_tools import parse_bulk

    with pytest.raises(HTTPException) as e:
        parse_bulk("xlsx", base64.b64encode(_BOMB).decode(), None)
    assert e.value.status_code == 413
    with pytest.raises(HTTPException) as e:
        parse_bulk("xlsx", base64.b64encode(_TRAVERSAL).decode(), None)
    assert e.value.status_code == 422
    assert parse_bulk("xlsx", base64.b64encode(_xlsx()).decode(), "fi_gl")


def test_workbook_readers_refuse_through_read_source() -> None:
    """Cockpit templates, mapping packs, source profiles, the SF and EWM round trip and the move sources all read
    through read_source."""
    from api.services.migration.workbook_formats import WorkbookError, read_source

    with pytest.raises(WorkbookError, match="too large|bomb"):
        read_source(_BOMB, "book.xlsx")
    with pytest.raises(WorkbookError, match="unsafe path"):
        read_source(_TRAVERSAL, "book.xlsx")
    with pytest.raises(WorkbookError, match="another archive"):
        read_source(_zip({"xl/workbook.xml": b"<x/>", "inner.zip": _xlsx()}), "book.xlsx")
    # an archive of workbooks (one level) is still read
    assert read_source(_zip({"a.xlsx": _xlsx()}), "pack.zip").members


def test_shadow_load_log_bpmn_certification_and_attachments_refuse() -> None:
    from api.services import bpmn_export, certification_pack
    from api.services.migration import sf_files
    from api.services.migration.shadow_load import parse_table

    with pytest.raises(ValueError):
        parse_table(_BOMB, "log.xlsx")
    with pytest.raises(ZipRejected):
        bpmn_export.import_zip(_TRAVERSAL)
    out = certification_pack.verify_bundle(_BOMB)
    assert out["ok"] is False and "bomb" in out["checks"][0]["detail"]
    with pytest.raises(ZipRejected):
        sf_files.zip_files([], _zip({"../photo.png": b"x"}), [], lambda n, b: None, "p/")
    # an attachment that is itself a docx or zip is stored as it is
    assert sf_files.zip_files([], _zip({"cv.docx": _xlsx()}), [], lambda n, b: None, "p/") == []


@pytest.mark.anyio
@pytest.mark.skipif(not os.getenv("MERIDIAN_TEST_DB_URL"), reason="requires MERIDIAN_TEST_DB_URL")
async def test_fix_sheet_import_route_refuses_a_bomb(monkeypatch: pytest.MonkeyPatch) -> None:
    from httpx import ASGITransport, AsyncClient

    from api.main import app
    from tests.route_auth import HEADERS, patch_tenant

    patch_tenant(monkeypatch, str(uuid.uuid4()))
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as c:
        for data, status in ((_BOMB, 413), (_TRAVERSAL, 422)):
            r = await c.post("/api/v1/work/import", headers=HEADERS,
                             files={"file": ("fix.xlsx", data, "application/octet-stream")})
            assert r.status_code == status, r.text


# ── inventory ───────────────────────────────────────────────────────────────────────────────────────────────────

_OPENERS = {"load_workbook", "read_excel", "ZipFile", "from_filelike", "ExcelFile", "open_workbook"}
# Modules that open only files Meridian itself wrote, never an upload, and why.
ALLOWED = {
    "api/services/report_render.py": "normalise_xlsx rewrites a workbook Meridian rendered",
    "api/services/sf_roundtrip.py": "stamp_xlsx opens Meridian's own template; uploads go through read_source",
}


def _opens(path: Path) -> list[int]:
    lines = []
    for node in ast.walk(ast.parse(path.read_text())):
        if not isinstance(node, ast.Call):
            continue
        f = node.func
        name = f.attr if isinstance(f, ast.Attribute) else f.id if isinstance(f, ast.Name) else ""
        if name not in _OPENERS:
            continue
        if name == "ZipFile":
            mode = node.args[1] if len(node.args) > 1 else next((k.value for k in node.keywords if k.arg == "mode"), None)
            if isinstance(mode, ast.Constant) and mode.value in ("w", "a", "x"):
                continue  # writing an archive
        lines.append(node.lineno)
    return lines


def test_every_module_that_opens_a_workbook_or_zip_passes_the_guard() -> None:
    bare = []
    for top in ("api", "workers"):
        for p in sorted((ROOT / top).rglob("*.py")):
            rel = p.relative_to(ROOT).as_posix()
            if "/tools/" in rel or rel in ALLOWED:
                continue
            lines = _opens(p)
            if lines and "zip_guard" not in p.read_text() and "_check_budget" not in p.read_text():
                bare.append(f"{rel}:{lines}")
    assert not bare, ("These open a workbook or zip without api/services/zip_guard.py; guard the upload, or add the "
                      f"module to ALLOWED with the reason it only opens Meridian's own files: {bare}")


def test_the_inventory_finds_an_opener() -> None:
    assert _opens(ROOT / "api/routes/work.py") and _opens(ROOT / "api/services/report_render.py")
