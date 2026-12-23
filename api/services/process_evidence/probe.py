"""Dry-run and live probe of the process evidence read (docs/phase2/W3-process-spec.md section 5.2 and open decision 2).

Two measurements cannot be made without a live system and are made once, by the integrator, with this module:

1. What the CDPOS read costs. CDPOS with VALUE_OLD and VALUE_NEW is wider than the 512 byte work area, so the table reader
   reads it in column groups. ``probe_cdpos`` reads one narrow slice both ways (with and without the two value fields) and
   reports the wall time of each. If the ratio is above 2 the spec says to read the values only for the three classes of
   ``sap.change_documents.CLASS_TABLES``: set ``MERIDIAN_EVIDENCE_CDPOS_SCOPE=mapped``.
2. Whether the S/4HANA table reader returns BSID and BSIK (compatibility views). ``probe_open_items`` reads ten rows of each.
   A refusal is recorded; the evidence run then marks the table ``not_read`` and shows no payable or receivable amount.

``plan_report`` needs no system: it prints the plan (tables, columns, windows, slices) for a system type and a licence.

Run (from the repository root, with the API environment, read only: RFC_READ_TABLE and row counts, no write)::

    python -m api.services.process_evidence.probe plan --system-type ecc
    python -m api.services.process_evidence.probe live --tenant <tenant uuid> --system <system uuid> [--cdpos-from 20261201 --cdpos-to 20261203]

``live`` connects to the system with the stored connection parameters, so run it out of hours on a system the owner named.
Every function takes the connector as an argument; tests pass a fake.
"""
from __future__ import annotations

import argparse
import json
import sys
import time
from datetime import date
from typing import Any, Optional

OPEN_ITEM_TABLES = ("BSIK", "BSID")


def plan_report(dictionary, system_type: str, licensed=None, today: Optional[date] = None) -> dict:
    """The plan of an evidence run without reading anything: per table the columns, the window and the slice count."""
    from sap.extraction_plan import evidence_gaps, evidence_module_names, plan_modules

    modules = evidence_module_names(licensed, system_type)
    plans = plan_modules(modules, dictionary, system_type=system_type, today=today or date.today())
    return {
        "modules": modules,
        "tables": {t: {"columns": len(p.columns()), "via": p.via, "slices": len(p.slices), "paged": p.paged,
                       "max_rows": p.max_rows or None, "where": p.where} for t, p in sorted(plans.items())},
        "gaps": evidence_gaps(modules, dictionary, system_type),
    }


def probe_cdpos(connector, dictionary, date_from: str, date_to: str, *, max_rows: int = 200_000,
                clock=time.monotonic) -> dict:
    """Wall time of one CDPOS slice read with and without the two value fields. ``date_from`` and ``date_to`` are
    YYYYMMDD and name the CDHDR window whose change documents are read; keep it to a day or two."""
    from sap.extraction_plan import evidence_fields

    t = dictionary.table("CDPOS")
    keys = list(dictionary.keys("CDPOS"))
    want = [c for c in sorted(evidence_fields("CDPOS", "ecc")) if c in t.fields]
    plain = [c for c in want if c not in ("VALUE_OLD", "VALUE_NEW")]
    hdr = connector.read_table_full("CDHDR", ["OBJECTCLAS", "OBJECTID", "CHANGENR"], list(dictionary.keys("CDHDR")),
                                    where=f"UDATE >= '{date_from}' AND UDATE <= '{date_to}'", max_rows=max_rows)
    out: dict[str, Any] = {"headers": len(hdr), "window": [date_from, date_to]}
    if len(hdr) == 0:
        return {**out, "error": "no change documents in the window; widen it"}
    cls = str(hdr["OBJECTCLAS"].iloc[0]).strip()
    ids = sorted({str(x).strip() for x in hdr[hdr["OBJECTCLAS"].astype(str).str.strip() == cls]["OBJECTID"]})[:60]
    from sap.extraction_plan import in_lists

    where = f"OBJECTCLAS = '{cls}' AND " + in_lists("OBJECTID", ids, 60)[0]
    times = {}
    for name, cols in (("without_values", plain), ("with_values", want)):
        t0 = clock()
        df = connector.read_table_full("CDPOS", cols, keys, where=where, max_rows=max_rows)
        times[name] = {"seconds": round(clock() - t0, 3), "rows": len(df), "columns": len(cols)}
    ratio = times["with_values"]["seconds"] / times["without_values"]["seconds"] \
        if times["without_values"]["seconds"] else None
    return {**out, "class": cls, "objects": len(ids), **times, "ratio": None if ratio is None else round(ratio, 2),
            "recommendation": ("MERIDIAN_EVIDENCE_CDPOS_SCOPE=mapped (the two-group read more than doubles the time)"
                               if ratio and ratio > 2 else "keep MERIDIAN_EVIDENCE_CDPOS_SCOPE=all")}


def probe_open_items(connector, dictionary, system_type: str, rows: int = 10) -> dict:
    """Does the table reader return BSIK and BSID, and how big are the whole-table reads. Never raises for a refusal."""
    from sap.extraction_plan import EVIDENCE_DATA, WIDE_READ_CELLS

    counts: dict[str, Optional[int]] = {}
    counts_error: Optional[str] = None
    try:
        counts = dict(connector.count_rows(list(OPEN_ITEM_TABLES + ("MARD", "MBEW"))) or {})
    except Exception as e:  # noqa: BLE001
        counts = {}
        counts_error = type(e).__name__
    else:
        counts_error = None
    out: dict[str, Any] = {"system_type": system_type, "count_error": counts_error, "tables": {}}
    for tb in OPEN_ITEM_TABLES:
        t = dictionary.table(tb)
        cols = [c for c in sorted(EVIDENCE_DATA[tb]) if t is not None and c in t.fields]
        entry: dict[str, Any] = {"in_dictionary": t is not None, "category": getattr(t, "category", None),
                                 "source_rows": counts.get(tb)}
        if counts.get(tb):
            entry["cells"] = int(counts[tb] or 0) * len(cols)
            entry["over_cell_limit"] = entry["cells"] > WIDE_READ_CELLS
        try:
            df = connector.read_table(tb, cols[:20], where=None, max_rows=rows) if cols else None
            entry.update(readable=df is not None and len(df) >= 0, rows_returned=0 if df is None else len(df))
        except Exception as e:  # noqa: BLE001 - a refusal is the answer, not an error
            entry.update(readable=False, refused=str(e)[:200])
        out["tables"][tb] = entry
    out["note"] = ("If a table is not readable the run records coverage not_read for it and shows no amount; the next "
                   "step is ACDOCA with the field list from that system's own dictionary (spec open decision 2).")
    return out


def _connector(tenant_id: str, system_id: str):
    """The same connector run_extraction uses, from the stored connection parameters. Read only."""
    from api.services.connectivity_manager import ConnectivityManager
    from workers.db import get_sync_engine, tenant_session

    session = tenant_session(get_sync_engine(), tenant_id)
    manager = ConnectivityManager(session, tenant_id)
    row = manager._load_system(system_id)
    params = manager._build_connection_params(row)
    connector = manager._get_connector(row.system_type, params)
    from api.services.source_design import dictionary_for

    return connector, dictionary_for(session, system_id, row.system_type), row.system_type, session


def main(argv: Optional[list[str]] = None) -> int:
    ap = argparse.ArgumentParser(prog="process_evidence.probe", description=__doc__.split("\n")[0])
    sub = ap.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("plan", help="print the plan, no system needed")
    p.add_argument("--system-type", default="ecc", choices=["ecc", "s4hana_onprem"])
    lv = sub.add_parser("live", help="measure the CDPOS read and the S/4HANA BSID/BSIK read on a system")
    lv.add_argument("--tenant", required=True)
    lv.add_argument("--system", required=True)
    lv.add_argument("--cdpos-from", default=None, help="YYYYMMDD, default two days ago")
    lv.add_argument("--cdpos-to", default=None, help="YYYYMMDD, default yesterday")
    a = ap.parse_args(argv)
    if a.cmd == "plan":
        from sap.ddic import get_dictionary

        d = get_dictionary("s4hana" if a.system_type == "s4hana_onprem" else "ecc6")
        print(json.dumps(plan_report(d, a.system_type), indent=2, default=str))
        return 0
    from datetime import timedelta

    today = date.today()
    connector, dictionary, system_type, session = _connector(a.tenant, a.system)
    try:
        report = {"open_items": probe_open_items(connector, dictionary, system_type),
                  "cdpos": probe_cdpos(connector, dictionary, a.cdpos_from or f"{today - timedelta(days=2):%Y%m%d}",
                                       a.cdpos_to or f"{today - timedelta(days=1):%Y%m%d}")}
    finally:
        connector.close()
        session.close()
    print(json.dumps(report, indent=2, default=str))
    return 0


if __name__ == "__main__":
    sys.exit(main())
