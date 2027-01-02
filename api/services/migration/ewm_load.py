"""SAP EWM as a load destination (phase P3): load objects and their order, the bin and sortation upload files, and
the expected side of the bin and quant reconciliation.

Sources, cited per fact below (docs/load/gaps.md R11):

* [MG] SAP, "Migrating from Business Suite EWM to Decentralized EWM on S/4HANA" (2021), chapter 6, p.15-16:
  https://help.sap.com/doc/e8a7d75960bf4c299eb2a5b2a4d697ee/2021/en-US/Migration%20Guide_EWM_to_EWM_on_S4HANA.pdf
* [KBA] KBA 2884164 names the five Migration Cockpit objects: Warehouse fixed bin assignment, Warehouse product,
  Warehouse stock, Warehouse storage bin, Warehouse storage bin sorting:
  https://userapps.support.sap.com/sap/support/knowledge/en/2884164
* [SBUP] SAP Help, "Storage Bin Migration" (SCM 7.0 EHP2): LE-WM to EWM through transactions /SCWM/SBUP (bins,
  table /SCWM/LAGP) and /SCWM/SRTUP (sortation, table /SCWM/LAGPS); the file matches structure
  /SCWM/S_LAGP_LSMW_MIG (bins) or /SCWM/S_LAGPS_LSMW (sortation); fields separated by a semicolon; the first line
  is ignored on upload; business function SCM_EWM_USAB_IMPL_1; the LE-WM LAGP field table:
  https://help.sap.com/saphelp_SCM700_ehp02/helpdata/en/47/d1d47a2297467886e0962fa13c6312/content.htm

**P3.1 objects and order.** OBJECTS holds the five Cockpit objects and the two file uploads with the predecessors
SAP documents; ``order`` places them in waves with load_plan.derived_order, the L9 pattern. A file upload stands in
for the Cockpit object of the same data (``alt_of``): a project picks one route per object. Prerequisites outside
EWM (Material, Batches, Vendor, ...) are listed, not ordered: they load through the ECC or S/4 objects (P1).
Not documented, so not an edge: the Warehouse product before the fixed bins ([MG] 6.4 names products replicated from
ERP, the Material, as the fixed bins' prerequisite).

**P3.2 files.** The Cockpit objects reuse cockpit_templates (the project's downloaded Cockpit template is the
layout). KBA 3472362 reports the EWM objects not available for the staging-table approach on S/4HANA 1709-2023
(its cause is behind a login and was not read); whether a target has staging tables for one is read from its
/1LT/DS_MAPPING, never assumed. The two upload files get their layout from the target's own DDIC: every field of
the structure, in its DDIC order, read live (discovery reads FILE_STRUCTURES for an EWM system). Neither structure
is in Meridian's bundle, so without the live read there is no layout: a written gap, never a guessed one.

**Dry run.** SAP documents no simulation mode for these uploads [R11]; the dry run is Meridian's target rules
(slice P1.1) on the file's rows, before the file is handed over. Meridian never writes to EWM: the customer uploads
the file in the transaction.

**Prefill** from the LE-WM source's LAGP rows through the SAP field table [SBUP] (BIN_FROM_LAGP). No mapping pack
for bins or quants: no canonical model has a bin or quant table (a written gap). The material side is the canonical
material model (slice M2, mapping_packs/canonical_material.yaml, material_warehouse from MLGN);
material_move.load_order(ewm=True) places the Warehouse product after the material's plant data.
"""
from __future__ import annotations

import csv
import io
from typing import Any, Optional

import pandas as pd

from api.services.migration.load_plan import derived_order
from api.services.migration.workbook import Column, Sheet
from sap.ddic import Dictionary

MG = "SAP EWM migration guide (2021) [MG]"
SBUP_DOC = "SAP Help, Storage Bin Migration [SBUP]"
LAGP, LAGPS, AQUA = "/SCWM/LAGP", "/SCWM/LAGPS", "/SCWM/AQUA"
BIN_STRUCTURE, SORT_STRUCTURE = "/SCWM/S_LAGP_LSMW_MIG", "/SCWM/S_LAGPS_LSMW"
# the DDIC names discovery reads for an EWM target, so the file layouts and read-backs come from it
FILE_STRUCTURES = (BIN_STRUCTURE, SORT_STRUCTURE, LAGPS)
SEP = ";"  # [SBUP]: "separated either by a semi-colon or a colon"
KIND = "ewm_file"

# key -> name (as SAP names it), route, table written (only where a cited source names it), predecessors in this
# registry, prerequisites outside it, source
OBJECTS: dict[str, dict[str, Any]] = {
    "storage_bin": {
        "name": "Warehouse storage bin", "route": "cockpit", "table": LAGP, "after": [],
        "needs": ["Supply chain unit (/SCWM/LGNBP, maintained in the target; no migration object, [MG] 6.1)",
                  "warehouse Customizing: storage sections, storage types, bin types, bin access types, fire "
                  "containment sections"],
        "source": f"{MG} 6.2 p.15; [KBA]"},
    "bin_sorting": {
        "name": "Warehouse storage bin sorting", "route": "cockpit", "table": LAGPS, "after": ["storage_bin"],
        "needs": ["warehouse Customizing: activity areas"], "source": f"{MG} 6.3 p.15; [KBA]; table: [SBUP]"},
    "fixed_bin": {
        "name": "Warehouse fixed bin assignment", "route": "cockpit", "table": "", "after": ["storage_bin"],
        "needs": ["Material: products replicated from the connected ERP system"], "source": f"{MG} 6.4 p.15; [KBA]"},
    "warehouse_product": {
        "name": "Warehouse product", "route": "cockpit", "table": "", "after": [],
        "needs": ["Material", "warehouse Customizing: warehouse number, storage types"],
        "source": f"{MG} 6.5 p.15-16; [KBA]"},
    "stock": {
        "name": "Warehouse stock", "route": "cockpit", "table": "", "after": ["storage_bin"],
        "needs": ["Material (products and packaging materials for stock in handling units)", "Batches",
                  "Vendor (special stock K, owner, entitled to dispose)", "WBS elements (special stock Q)",
                  "Purchasing info record, info category Consignment (special stock K)",
                  "Sales order (special stock E)"],
        "source": f"{MG} 6.6 p.16; [KBA]"},
    "sbup": {
        "name": "/SCWM/SBUP storage bin upload", "route": "file", "table": LAGP, "structure": BIN_STRUCTURE,
        "alt_of": "storage_bin", "after": [], "needs": ["business function SCM_EWM_USAB_IMPL_1"],
        "source": SBUP_DOC},
    "srtup": {
        "name": "/SCWM/SRTUP sortation upload", "route": "file", "table": LAGPS, "structure": SORT_STRUCTURE,
        "alt_of": "bin_sorting", "after": ["sbup"],
        "needs": ["business function SCM_EWM_USAB_IMPL_1", "the target's activities of warehouse process "
                  "category 8 (cross-line stock put away) and 2 (stock removal)"],
        "source": f"{SBUP_DOC}; after the bins as the bin sorting object is ([MG] 6.3)"},
}
FILES = {"bins": "sbup", "sortation": "srtup"}


def order(chosen: Optional[list[str]] = None) -> dict:
    """The load order of the ``chosen`` objects (default: the five Cockpit objects): {order, wave, edges, cycles,
    prerequisites {key: [...]}, objects}. A predecessor that was not chosen is replaced by the chosen object standing
    for it (a file upload for its Cockpit object, or back); one neither chosen nor stood for is listed as a
    prerequisite, not ordered."""
    keys = list(dict.fromkeys(chosen or [k for k, o in OBJECTS.items() if o["route"] == "cockpit"]))
    unknown = [k for k in keys if k not in OBJECTS]
    if unknown:
        raise ValueError(f"not an EWM load object: {', '.join(unknown)}")
    stands = {o.get("alt_of"): k for k, o in OBJECTS.items() if o.get("alt_of") in OBJECTS and k in keys}
    stands.update({k: o["alt_of"] for k, o in OBJECTS.items() if o.get("alt_of") in keys and k not in keys})
    edges, needs = [], {k: list(OBJECTS[k]["needs"]) for k in keys}
    for k in keys:
        for p in OBJECTS[k]["after"]:
            b = p if p in keys else stands.get(p)
            if b in keys:
                edges.append({"before": b, "after": k, "via": OBJECTS[k]["source"], "required": True})
            else:
                needs[k].append(f"{OBJECTS[p]['name']} (load it first, or choose it)")
    got = derived_order(keys, edges)
    return {**got, "prerequisites": needs, "objects": {k: OBJECTS[k] for k in keys}}


# ── P3.2: the upload files ───────────────────────────────────────────────────

# EWM /SCWM/LAGP field <- LE-WM LAGP field, as [SBUP]'s table maps them one to one
BIN_FROM_LAGP = {
    "LGNUM": "LGNUM", "LGTYP": "LGTYP", "LGPLA": "LGPLA", "LGBER": "LGBER", "LPTYP": "LPTYP", "SKZUA": "SKZUA",
    "SKZUE": "SKZUE", "SKZSI": "SKZSI", "MAX_WEIGHT": "LGEWI", "UNIT_W": "GEWEI", "KZINV": "KZINV",
    "BRAND": "BRAND", "MAX_CAPA": "LKAPV", "VERIF": "VERIF", "X_CORD": "XCORD", "Y_CORD": "YCORD", "Z_CORD": "ZCORD",
}
# in [SBUP]'s table but not prefilled, each with its reason
BIN_NOT_PREFILLED = {
    "PLAUF ANZLE MAXLE WEIGHT FCAPA": "[SBUP]: 'Is set by ISU'",
    "KZLER": "[SBUP]: 'Is always checked'",
    "UNAME LAEDT": "[SBUP]: set to the processor and the date of the upload",
    "MOVED_AT CLEARED_AT IDATU": "a date and a time become one timestamp; [SBUP] does not give its form in the file",
    "SPGRU": "[SBUP]: translated into a user status of the same name, no field of the file",
    "SORLP REIHF": "[SBUP]: the sortation file's SRT_NR",
}
# [SBUP]: the activities of warehouse process category 8 take SORLP, those of category 2 take REIHF
SORT_FIELD = {"8": "SORLP", "2": "REIHF"}


class EwmFileError(ValueError):
    """The file cannot be made; ``cells`` lists every refused cell."""

    def __init__(self, message: str, cells: Optional[list[dict]] = None):
        super().__init__(message)
        self.cells = cells or []


def _s(v: Any) -> str:
    return "" if v is None or (isinstance(v, float) and pd.isna(v)) else str(v).strip()


def structure_fields(dictionary: Dictionary, kind: str) -> list:
    """The DDIC fields of the upload's structure, in DDIC order. Raises EwmFileError when the target's DDIC was not
    read: the layout is never guessed."""
    spec = OBJECTS[FILES[kind]]
    t = dictionary.table(spec["structure"])
    if t is None or not t.fields:
        raise EwmFileError(f"The structure {spec['structure']} of {spec['name']} is not in the target's dictionary. "
                           "Run the target's discovery (it reads the structure's fields over RFC), then try again.")
    return list(t.fields.values())


def file_sheet(dictionary: Dictionary, kind: str) -> Sheet:
    """The upload's one sheet: the structure's fields but the client ([SBUP]: 'the logon client is taken'); a key
    field of the table it fills is required."""
    spec = OBJECTS[FILES[kind]]
    keys = set(dictionary.keys(spec["table"]))
    cols = [Column(header=f.name, id=f.name, label=f.description, mandatory=f.name in keys, pos=i,
                   table=spec["structure"], type="NUMBER" if f.type in ("DEC", "QUAN", "CURR", "INT4") else "",
                   max_length=f.length if f.type in ("CHAR", "NUMC") else 0)
            for i, f in enumerate(x for x in structure_fields(dictionary, kind) if x.type != "CLNT")]
    return Sheet(spec["structure"], "grid", cols)


def prefill_bins(lagp: pd.DataFrame, lgnum: Optional[str] = None) -> list[dict]:
    """/SCWM/LAGP-named rows from LE-WM LAGP rows ([SBUP]'s one-to-one fields); ``lgnum``, the EWM warehouse number,
    replaces the ERP one as SAP's download does."""
    out = []
    for r in lagp.to_dict(orient="records"):
        rec = {ewm: _s(r.get(src)) for ewm, src in BIN_FROM_LAGP.items() if src in r}
        if lgnum:
            rec["LGNUM"] = lgnum
        out.append(rec)
    return out


def prefill_sortation(lagp: pd.DataFrame, activities: dict[str, str], lgnum: Optional[str] = None) -> dict:
    """{rows, alphanumeric}: one /SCWM/LAGPS row per bin and activity ({activity: process category 8 or 2}, the
    target's Customizing, project data): AAREA the bin's storage type, SRT_NR its SORLP or REIHF ([SBUP]). EWM takes
    numeric sort values only; an alphanumeric one is left blank and counted (SAP's download resorts them, from 1,
    per storage type)."""
    rows, alpha = [], 0
    for r in lagp.to_dict(orient="records"):
        for act, cat in sorted(activities.items()):
            src = SORT_FIELD.get(str(cat))
            if not src:
                continue
            v = _s(r.get(src))
            if v and not v.isdigit():
                alpha += 1
                v = ""
            rows.append({"LGNUM": lgnum or _s(r.get("LGNUM")), "LGPLA": _s(r.get("LGPLA")), "ACT_TYPE": act,
                         "AAREA": _s(r.get("LGTYP")), "LGTYP": _s(r.get("LGTYP")), "LGBER": _s(r.get("LGBER")),
                         "SRT_NR": str(int(v)) if v else ""})
    return {"rows": rows, "alphanumeric": alpha}


def build_file_template(dictionary: Dictionary, kind: str, rows: list[dict],
                        config: Optional[dict[str, list[dict]]] = None, marker: Optional[dict] = None) -> tuple[bytes, dict]:
    """(xlsx, summary): the collection workbook of an upload file (cockpit_templates.build: help, dropdowns from the
    target rules, prefill, status column, marker), laid out as the structure read from the target."""
    from api.services.migration import cockpit_templates as ct

    spec = OBJECTS[FILES[kind]]
    sheet = file_sheet(dictionary, kind)
    return ct.build([sheet], dictionary, prefill={sheet.name: rows}, config=config,
                    ddic={spec["structure"]: spec["table"]}, marker={**(marker or {}), KIND: kind},
                    cover_text={"Template": f"Data collection for {spec['name']}, laid out as the structure "
                                            f"{spec['structure']} read from the target's DDIC.",
                                "Migration object": spec["name"],
                                "Load": f"Download the checked file from Meridian (semicolon separated, a header "
                                        f"line SAP ignores) and upload it in transaction "
                                        f"{spec['name'].split()[0]}. SAP documents no simulation for it: "
                                        "Meridian's dry run of the target rules is the check ([SBUP])."})


def filled(data: bytes, filename: str = "filled.xlsx") -> tuple[str, pd.DataFrame, dict]:
    """(kind, rows, marker) of a filled upload workbook (cockpit_templates.filled). Raises EwmFileError when it is
    not one."""
    from api.services.migration import cockpit_templates as ct

    frames, marker = ct.filled(data, filename)
    kind = str(marker.get(KIND) or "")
    if kind not in FILES:
        raise EwmFileError("This is not an EWM upload workbook Meridian made.")
    df = frames.get(OBJECTS[FILES[kind]]["structure"])
    return kind, df if df is not None else pd.DataFrame(), marker


def dry_run(dictionary: Dictionary, kind: str, df: pd.DataFrame, rules: list[dict],
            values: Optional[dict] = None) -> dict:
    """The target rules (slice P1.1) on the file's rows, as a staging dry run runs them (staging_load.
    target_findings): the rules of the table the upload fills, and the structure's value rules. {errors, warnings,
    records, by_rule, not_run, rules}; an error blocks the file."""
    from api.services.migration.staging_load import StagingField, target_findings

    spec = OBJECTS[FILES[kind]]
    judge = spec["table"] if dictionary.table(spec["table"]) else spec["structure"]
    t = dictionary.table(judge)
    fields = [StagingField(f.name, f.key, f.type or "", f.length, f.decimals) for f in t.fields.values()] if t else []
    sel = [r for r in rules if r.get("set") in (spec["table"], spec["structure"])]
    got = target_findings(sel, values, {spec["structure"]: judge}, {spec["structure"]: df}, {judge: fields})
    return {**got["tables"].get(spec["structure"], {"errors": 0, "warnings": 0, "records": 0, "by_rule": []}),
            "not_run": len(got["not_run"]), "rules": len(sel), "rows": len(df)}


def to_csv(dictionary: Dictionary, kind: str, df: pd.DataFrame) -> bytes:
    """The upload file: every field of the structure in DDIC order, semicolon separated, a header line of the field
    texts (SAP ignores the first line). A value holding the separator, a quote or a line break is refused: [SBUP]
    documents no quoting."""
    fields = structure_fields(dictionary, kind)
    bad = [{"row": i + 1, "field": c, "reason": "holds a semicolon, a quote or a line break"}
           for i, r in enumerate(df.to_dict(orient="records")) for c, v in r.items()
           if any(x in _s(v) for x in (SEP, '"', "\n", "\r"))]
    if bad:
        raise EwmFileError("Some values cannot go into a semicolon separated file.", bad)
    out = io.StringIO()
    w = csv.writer(out, delimiter=SEP, quoting=csv.QUOTE_NONE, lineterminator="\r\n", escapechar=None)
    w.writerow([f.description or f.name for f in fields])
    for r in df.to_dict(orient="records"):
        w.writerow([_s(r.get(f.name)) for f in fields])
    return out.getvalue().encode("utf-8")


# ── P3.3: the expected side of the bin and quant reconciliation ──────────────


def expected_quants(lqua: pd.DataFrame) -> pd.DataFrame:
    """LE-WM quants (LQUA) as the stock to find in EWM: bin LGPLA, product MATNR, batch CHARG, total quantity
    GESME, unit MEINS (ECC DDIC LQUA). A stock move keeps the quant's product, batch and quantity; the bin is the one
    the bin upload carried."""
    cols = {"LGPLA": "LGPLA", "MATNR": "MATNR", "CHARG": "CHARG", "GESME": "QUAN", "MEINS": "UNIT"}
    return lqua[[c for c in cols if c in lqua.columns]].rename(columns=cols)
