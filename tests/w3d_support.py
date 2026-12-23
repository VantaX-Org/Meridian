"""Lane D test world: snapshot-shaped DuckDB tables for vendors, customers and materials, and fakes of the lane A
spine (process_evidence.views, master_view, current)."""
from __future__ import annotations

from datetime import date

import duckdb
import pandas as pd

EVIDENCE_DATE = date(2026, 12, 1)   # dormant_months 24 -> cut-off 2024-12-01
CUTOFF = date(2024, 12, 1)
OLD, RECENT = "20190101", "20260101"
WORLD_TABLES = ("CDHDR", "EKKO", "EKPO", "EKBE", "RBKP", "BSIK", "BSID", "VBAK", "LIKP", "VBRK", "VBAP", "LIPS",
                "VBRP", "EBAN", "AUFK", "AFKO", "MARD", "MBEW", "VBUP")
COLUMNS = {
    "CDHDR": ["OBJECTCLAS", "OBJECTID", "UDATE"], "EKKO": ["EBELN", "LIFNR", "BUKRS", "EKORG", "BEDAT", "BSART", "BSTYP",
                                                           "LOEKZ"],
    "EKPO": ["EBELN", "MATNR", "WERKS", "LOEKZ", "ELIKZ"], "EKBE": ["EBELN", "BUDAT"],
    "RBKP": ["LIFNR", "BUKRS", "BUDAT"], "BSIK": ["LIFNR", "BUKRS", "BUDAT"], "BSID": ["KUNNR", "BUKRS", "BUDAT"],
    "VBAK": ["VBELN", "KUNNR", "VKORG", "VTWEG", "SPART", "ERDAT", "AUART", "GBSTK"], "LIKP": ["VBELN", "KUNNR", "ERDAT", "LFART", "WADAT_IST"],
    "VBRK": ["VBELN", "KUNAG", "BUKRS", "FKDAT", "FKART", "RFBSK", "FKSTO"], "VBAP": ["VBELN", "MATNR", "WERKS"],
    "LIPS": ["VBELN", "MATNR", "WERKS"], "VBRP": ["VBELN", "MATNR"], "EBAN": ["MATNR", "WERKS", "ERDAT"],
    "AUFK": ["AUFNR", "WERKS", "ERDAT"], "AFKO": ["AUFNR", "PLNBEZ"], "MARD": ["MATNR"], "MBEW": ["MATNR"],
    "VBUP": ["VBELN", "POSNR", "GBSTA"],
}
MASTER = {
    "LFA1": (["LIFNR", "ERDAT", "LOEVM"], [["V1", OLD, ""], ["V2", OLD, ""], ["V3", OLD, ""], ["V4", RECENT, ""],
                                           ["V5", OLD, "X"]]),
    "LFB1": (["LIFNR", "BUKRS", "ERDAT", "LOEVM"], [["V1", "1000", OLD, ""], ["V1", "2000", OLD, ""],
                                                    ["V2", "1000", OLD, ""], ["V3", "1000", OLD, ""],
                                                    ["V5", "1000", OLD, ""]]),
    "LFM1": (["LIFNR", "EKORG", "ERDAT", "LOEVM"], [["V1", "P1", OLD, ""], ["V3", "P1", OLD, ""]]),
    "KNA1": (["KUNNR", "ERDAT", "LOEVM"], [["C1", OLD, ""]]),
    "KNB1": (["KUNNR", "BUKRS", "ERDAT", "LOEVM"], [["C1", "1000", OLD, ""]]),
    "KNVV": (["KUNNR", "VKORG", "VTWEG", "SPART", "ERDAT", "LOEVM"], [["C1", "1000", "10", "00", OLD, ""]]),
    "MARA": (["MATNR", "ERSDA", "LVORM"], [["M1", OLD, ""], ["M2", OLD, ""]]),
    "MARC": (["MATNR", "WERKS", "LVORM"], [["M1", "1000", ""], ["M2", "1000", ""]]),
}
ROWS = {  # activity: V2 has a recent PO; V3 a very old one; V1 nothing; M2 a recent requisition
    "EKKO": [["4500000001", "V2", "1000", "P1", RECENT, "NB", "F", ""], ["4500000002", "V3", "1000", "P1", OLD, "NB", "F", ""]],
    "EBAN": [["M2", "1000", RECENT]],
}


def frame(table: str, cols: list[str], rows: list[list[str]]) -> pd.DataFrame:
    df = pd.DataFrame(rows, columns=[f"{table}.{c}" for c in cols], dtype="object")
    return df if rows else pd.DataFrame({f"{table}.{c}": pd.Series([], dtype="string") for c in cols})


def world(con: "duckdb.DuckDBPyConnection", *, rows: dict | None = None, skip: tuple[str, ...] = ()
          ) -> tuple[dict[str, str], dict[str, str]]:
    """(evidence views, master views). ``skip`` leaves a table unread (absent from the views)."""
    rows = {**ROWS, **(rows or {})}
    views, masters = {}, {}
    for t in WORLD_TABLES:
        if t in skip:
            continue
        con.register(f"e_{t}", frame(t, COLUMNS[t], rows.get(t, [])))
        views[t] = f"e_{t}"
    for t, (cols, data) in MASTER.items():
        con.register(f"m_{t}", frame(t, cols, data))
        masters[t] = f"m_{t}"
    return views, masters


def coverage(skip: tuple[str, ...] = (), partial: tuple[str, ...] = ()) -> dict:
    return {t: {"status": "partial" if t in partial else "ok"} for t in WORLD_TABLES if t not in skip}


def run(**over) -> dict:
    base = {"id": "00000000-0000-0000-0000-0000000000a1", "tenant_id": "00000000-0000-0000-0000-0000000000b1",
            "system_id": "00000000-0000-0000-0000-0000000000c1", "evidence_date": EVIDENCE_DATE,
            "doc_from": CUTOFF, "changedoc_from": CUTOFF, "coverage": coverage()}
    return {**base, **over}


def total(object_id: str, kind: str = "ap_open_item", org_key: str = "BUKRS=1000", docs: int = 2,
          by_currency: dict | None = None) -> dict:
    return {"object_id": object_id, "org_key": org_key, "kind": kind, "doc_count": docs, "by_currency": by_currency}
