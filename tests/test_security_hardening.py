"""Log masking, HSTS, audit export chain columns and the offline chain link check."""
from __future__ import annotations

import importlib.util
import logging
import pathlib

from api.routes.audit import _COLUMNS
from api.utils.log_masking import MaskingFilter, mask

_spec = importlib.util.spec_from_file_location(
    "verify_audit_export", pathlib.Path(__file__).parent.parent / "scripts" / "verify_audit_export.py")
_mod = importlib.util.module_from_spec(_spec)  # type: ignore[arg-type]
_spec.loader.exec_module(_mod)  # type: ignore[union-attr]


def test_mask_secrets_and_emails() -> None:
    assert "hunter2" not in mask("login password=hunter2 ok")
    assert "abc123xyz" not in mask('{"client_secret": "abc123xyz"}')
    assert "tok123456789" not in mask("Authorization: Bearer tok123456789")
    assert "s3cret" not in mask("postgresql://app:s3cret@db:5432/m")
    assert "mk_****" in mask("key mk_ab12cd.abcdefghijkl1234")
    assert mask("mail jane.doe@example.com now") == "mail j***@example.com now"
    assert "eyJhbGciOi" not in mask("t=eyJhbGciOiJIUzI1.eyJzdWIiOiIxMjM0.sigsigsig")
    assert mask("plant 1000 material 4711") == "plant 1000 material 4711"


def test_filter_masks_args_and_tracebacks() -> None:
    try:
        raise ValueError("bad password=p4ss for bob@corp.com")
    except ValueError:
        import sys
        rec = logging.LogRecord("t", logging.ERROR, __file__, 1, "user %s token=%s", ("bob@corp.com", "abcdef123"),
                                sys.exc_info())
    assert MaskingFilter().filter(rec)
    out = logging.Formatter("%(message)s").format(rec)
    assert "bob@corp.com" not in out and "abcdef123" not in out and "p4ss" not in out


def test_hsts_only_over_https() -> None:
    from fastapi import FastAPI
    from fastapi.testclient import TestClient

    from api.main import SecurityHeadersMiddleware

    app = FastAPI()
    app.add_middleware(SecurityHeadersMiddleware)
    app.get("/x")(lambda: {"ok": 1})
    c = TestClient(app)
    assert "strict-transport-security" not in c.get("/x").headers
    assert "max-age" in c.get("/x", headers={"x-forwarded-proto": "https"}).headers["strict-transport-security"]


def test_export_carries_chain_columns() -> None:
    assert {"chain_seq", "prev_hash", "row_hash"} <= {c.strip() for c in _COLUMNS.split(",")}


def test_offline_link_check_finds_a_break_and_reports_gaps() -> None:
    rows = [{"chain_seq": "1", "prev_hash": "0", "row_hash": "a"}, {"chain_seq": "2", "prev_hash": "a", "row_hash": "b"},
            {"chain_seq": "3", "prev_hash": "X", "row_hash": "c"}, {"chain_seq": "6", "prev_hash": "z", "row_hash": "d"}]
    r = _mod.check_links(rows)
    assert r["broken_links"] == [3] and r["gaps"] == [(4, 5)] and not r["ok"]
    assert _mod.check_links(rows[:2])["ok"]
