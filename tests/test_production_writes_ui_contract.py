"""The screens recognise the live-write gate's production refusals by their sentence (routes answer it as the detail,
workers record it as the reason), so the frontend holds the two sentences verbatim in frontend/lib/api/v2/sys.ts.
This fails when the gate's words change and the screens would stop recognising them."""
import json
from pathlib import Path

from api.services import live_write_gate as gate

SYS_TS = Path(__file__).resolve().parents[1] / "frontend" / "lib" / "api" / "v2" / "sys.ts"


def test_the_frontend_holds_the_gate_production_sentences_verbatim():
    src = SYS_TS.read_text(encoding="utf-8")
    assert f"GATE_PRODUCTION_NOT_OPENED = {json.dumps(gate.PRODUCTION_NOT_OPENED)};" in src
    assert f"GATE_PRODUCTION = {json.dumps(gate.PRODUCTION)};" in src


def test_the_frontend_holds_the_write_credential_refusals_verbatim():
    from api.services import write_credential as wc

    src = SYS_TS.read_text(encoding="utf-8")
    assert f"GATE_NO_WRITE_CREDENTIAL = {json.dumps(wc.NO_WRITE_CREDENTIAL)};" in src
    assert f"GATE_NO_STAGING_WRITE = {json.dumps(wc.NO_STAGING_WRITE)};" in src
