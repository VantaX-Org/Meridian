"""Deterministic report rendering (docs/phase2/W6 section 2.2): one clock, no moving metadata, recorded inputs."""
from __future__ import annotations

import dataclasses
import io
import re
import time
import zipfile
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from pathlib import Path

import pytest
from markupsafe import Markup

from api.services import report_render as rr

T0 = datetime(2026, 12, 1, 8, 30, 0, tzinfo=timezone.utc)


def test_pdf_same_inputs_same_bytes():
    pytest.importorskip("weasyprint")
    from api.services import pdf_reports as pr
    from tests import pdf_fixtures as fx

    def render(at: datetime) -> bytes:
        with rr.pinned(at):
            ctx = pr.analysis_context(fx.V2, fx.FINDINGS2, tenant_name=fx.TENANT, scoring={}, system=fx.SYSTEM)
            return pr.render("analysis_report.html", ctx)

    a = render(T0)
    time.sleep(2.1)
    assert render(T0) == a
    assert render(T0 + timedelta(hours=1)) != a


def _sheet():
    from api.services.branded_xlsx import ColumnSpec, SheetSpec

    return SheetSpec("Data", [ColumnSpec("a", "A"), ColumnSpec("b", "B", "datetime")],
                     [{"a": "x", "b": T0}, {"a": "y", "b": None}])


def _book(at: datetime) -> bytes:
    from api.services.branded_xlsx import build_workbook

    return build_workbook(tenant_name="T", run_label="R", run_id="1", title="X", sheets=[_sheet()], generated_at=at)


def test_workbook_same_inputs_same_bytes():
    a = _book(T0)
    time.sleep(2.1)
    assert _book(T0) == a
    assert _book(T0 + timedelta(minutes=5)) != a
    with zipfile.ZipFile(io.BytesIO(a)) as z:
        assert {i.date_time for i in z.infolist()} == {(2026, 12, 1, 8, 30, 0)}
        core = z.read("docProps/core.xml").decode()
    assert "2026-12-01T08:30:00" in core
    assert not re.search(r"20\d\d-\d\d-\d\dT[\d:]+", core.replace("2026-12-01T08:30:00", ""))


def test_normalise_keeps_member_order_and_content():
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        z.writestr("b.txt", "1")
        z.writestr("a.txt", "2")
    out = rr.normalise_xlsx(buf.getvalue(), T0)
    with zipfile.ZipFile(io.BytesIO(out)) as z:
        assert z.namelist() == ["b.txt", "a.txt"] and z.read("a.txt") == b"2"


def test_builders_read_only_the_render_clock():
    root = Path(__file__).resolve().parents[1] / "api" / "services"
    bad = re.compile(r"datetime\.now|utcnow|time\.time\(|date\.today|datetime\.today|time\.monotonic")
    for name in ("pdf_reports.py", "workbook_report.py", "cleaning_workbook.py", "branded_xlsx.py"):
        hits = [ln for ln in (root / name).read_text().splitlines() if bad.search(ln) and not ln.lstrip().startswith("#")]
        assert not hits, (name, hits)


def test_inputs_digest_names_the_changed_key():
    with rr.pinned(T0):
        a = rr.inputs_digest("t.html", {"tenant_name": "A", "rows": [1, 2], "x": {"k": "v"}})
        b = rr.inputs_digest("t.html", {"tenant_name": "B", "rows": [1, 2], "x": {"k": "v"}})
    diff = {k for k in a["keys"] if a["keys"][k] != b["keys"][k]}
    assert diff == {"tenant_name"} and a["sha256"] != b["sha256"]


def test_digest_copes_with_markup_sets_dataclasses_and_addresses():
    @dataclasses.dataclass
    class Spec:
        title: str
        rows: set

    class Odd:  # default repr carries a memory address
        pass

    def ctx():
        return {"m": Markup("<b>x</b>"), "d": Decimal("1.50"), "dt": T0, "s": {3, 1, 2}, "fs": frozenset({"b", "a"}),
                "spec": Spec("t", {"z", "y"}), "odd": Odd()}

    with rr.pinned(T0):
        assert rr.inputs_digest("t", ctx()) == rr.inputs_digest("t", ctx())
    assert b"0x" not in rr.canonical(ctx())


def test_render_clock_is_whole_seconds_pinned_and_shared_by_a_recording():
    assert rr.render_clock().microsecond == 0 and rr.render_clock().tzinfo is not None
    with rr.pinned(T0.replace(microsecond=999)):
        assert rr.render_clock() == T0
    with rr.recording() as rec:
        time.sleep(1.1)
        assert rr.render_clock() == rec.at


def test_recording_is_shared_with_a_thread_and_survives_a_failed_record():
    import asyncio

    async def go():
        rec = rr.begin()
        await asyncio.to_thread(rr.record_inputs, "t", {"a": 1})
        await asyncio.to_thread(rr.note_args, "pdf", kind="board", vid="v")
        return rec

    rec = asyncio.run(go())
    f = rec.fields()
    assert f and f["render_inputs"]["args"]["kind"] == "board" and f["renderer"].startswith("meridian ")
    with rr.recording() as r2:
        rr.record_inputs("t", {"a": {1: "a", "b": "c"}})  # mixed key types cannot be sorted: recorded as nothing, no raise
    assert r2.fields() is None


def test_a_second_different_report_marks_a_bundle():
    with rr.recording() as rec:
        rr.note_args("cleaning_workbook", vid="1", module="m")
        rr.note_args("cleaning_workbook", vid="2", module="m")
        rr.record_inputs("workbook", {"a": 1})
    assert rec.fields()["render_inputs"]["bundle"] is True
