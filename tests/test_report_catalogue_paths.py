"""Every report catalogue entry points at a GET route the app really serves, so the reports screen can build it."""

import re

from fastapi.routing import APIRoute

from api.main import app
from api.routes.reports import _CATALOGUE


def _routes(routes):
    # Newer FastAPI keeps an included router nested under ``original_router`` instead of flattening it.
    for r in routes:
        if hasattr(r, "original_router"):
            yield from _routes(r.original_router.routes)
        yield r


def _get_patterns() -> list[re.Pattern[str]]:
    out = []
    for r in _routes(app.routes):
        if isinstance(r, APIRoute) and "GET" in r.methods:
            out.append(re.compile("^" + re.sub(r"\{[^}]+\}", "[^/]+", re.escape(r.path).replace(r"\{", "{").replace(r"\}", "}")) + "$"))
    return out


def test_every_catalogue_entry_has_a_served_path():
    pats = _get_patterns()
    for rid, _name, _fmt, _about, _sections, _pages, _requires, path, _stored in _CATALOGUE:
        assert path, f"catalogue entry {rid} has no path"
        sample = path.split("?")[0].format(v="00000000-0000-0000-0000-000000000001", module="material_master",
                                          record="MAT-1")
        assert any(p.match(sample) for p in pats), f"catalogue entry {rid} points at {sample}, which no GET route serves"


def test_record_fix_sheet_points_at_the_record_route():
    path = next(e[7] for e in _CATALOGUE if e[0] == "record")
    assert path == "/api/v1/reports/record/{v}/{record}.pdf"
