"""Peer outliers — values far from what comparable records hold. Reported
separately and never scored: an outlier is a question, not a defect.

Values are compared in log10 space (weights and prices are log-normal, and
the errors that matter are orders of magnitude: a shifted decimal, grams
entered as kilograms), within peer groups that share the unit and currency,
using the modified z-score (median / MAD; mean absolute deviation when MAD is
0). Only groups of ≥ MIN_GROUP records are judged; |z| > THRESHOLD flags.

Beyond the hand-written SPECS, every QUAN, CURR and DEC field of an extracted
table gets a generated spec from the DDIC (see ``generated_specs``), and each
table gets one multivariate pass over its correlated numeric fields (see
``_multivariate``): a record whose fields are each plausible but whose
combination is not, such as a gross weight far below its net weight.
"""

from __future__ import annotations

from typing import Any

import numpy as np
import pandas as pd

from checks.base import record_keys, sap_number
from checks.frames import TableFrames, _graph

MIN_GROUP = 10
THRESHOLD = 5.0
MIN_FACTOR = 3.0  # and at least 3x off the peer median: a 1 % difference in a uniform group is not an outlier
MAX_REPORTED = 200
MAX_GENERATED = 150  # ponytail: hard cap on generated specs per run; rank fields by fill rate if the cap bites
MV_MAX_FIELDS = 4
MV_MIN_CORR = 0.6
MV_MAX_ROWS = 200_000  # ponytail: multivariate fit uses the first rows only; sample randomly if extracts are ordered
CHI2_MEDIAN = {2: 1.386, 3: 2.366, 4: 3.357}  # chi-square quantiles by dimension; scipy is not a dependency
CHI2_999 = {2: 13.816, 3: 16.266, 4: 18.467}
_ORG = ("BWKEY", "WERKS", "BUKRS", "VKORG", "EKORG")  # org fields that imply one currency
_CODE = ("MATKL", "MTART", "WERKS", "BWKEY", "BUKRS", "VKORG", "EKORG")

# value (numerator [/ denominator]) compared within `per`
SPECS: tuple[dict[str, Any], ...] = (
    {"id": "OUT-MARA-NTGEW", "module": "material_master", "value": ["MARA.NTGEW"], "per": ["MARA.MATKL", "MARA.GEWEI"],
     "grain": "MARA", "label": "Net weight vs. materials of the same material group and weight unit"},
    {"id": "OUT-MARA-BRGEW", "module": "material_master", "value": ["MARA.BRGEW"], "per": ["MARA.MATKL", "MARA.GEWEI"],
     "grain": "MARA", "label": "Gross weight vs. materials of the same material group and weight unit"},
    {"id": "OUT-MARA-VOLUM", "module": "material_master", "value": ["MARA.VOLUM"], "per": ["MARA.MATKL", "MARA.VOLEH"],
     "grain": "MARA", "label": "Volume vs. materials of the same material group and volume unit"},
    {"id": "OUT-MBEW-STPRS", "module": "material_master", "value": ["MBEW.STPRS", "MBEW.PEINH"],
     "per": ["MARA.MATKL", "MARA.MEINS", "MBEW.BWKEY"], "grain": "MBEW", "when": {"MBEW.VPRSV": "S"},
     "label": "Standard price per unit vs. materials of the same group, base unit and valuation area"},
    {"id": "OUT-MBEW-VERPR", "module": "material_master", "value": ["MBEW.VERPR", "MBEW.PEINH"],
     "per": ["MARA.MATKL", "MARA.MEINS", "MBEW.BWKEY"], "grain": "MBEW", "when": {"MBEW.VPRSV": "V"},
     "label": "Moving average price per unit vs. materials of the same group, base unit and valuation area"},
    {"id": "OUT-EKPO-NETPR", "module": "mm_purchasing", "value": ["EKPO.NETPR", "EKPO.PEINH"],
     "per": ["EKPO.MATNR", "EKPO.MEINS", "EKKO.WAERS"], "grain": "EKPO",
     "label": "PO net price per unit vs. other PO items for the same material, order unit and currency"},
)


def _modified_z(x: pd.Series, by: list[pd.Series]) -> pd.Series:
    """Modified z-score of ``x`` within its ``by`` group; 0 in groups under MIN_GROUP.
    Grouped transforms only: a Python call per group is minutes at millions of rows."""
    dev = x - x.groupby(by).transform("median")
    spread = dev.abs().groupby(by)
    mad, mean_ad = spread.transform("median"), spread.transform("mean")
    z = (0.6745 * dev / mad).where(mad > 0, (dev / (1.253314 * mean_ad)).where(mean_ad > 0, 0.0))
    return z.where(x.groupby(by).transform("size") >= MIN_GROUP, 0.0)


def _reference(table: str, fields: list, i: int, frames: TableFrames) -> list[str] | None:
    """The unit or currency column a QUAN or CURR field is measured in. The repo DDIC carries
    no REFFIELD, so this reads it from DDIC order: SAP places the unit right after (or before)
    the run of quantities it qualifies. Fallbacks: the table's base unit, MARA's base unit for
    material tables; a currency key in the table or a parent table; an org field that fixes the
    currency. None when nothing fits: an unknown unit makes peers meaningless."""
    f, names = fields[i], {x.name for x in fields}
    want = {"QUAN": "UNIT", "CURR": "CUKY"}.get(f.type)
    if want is None:
        return []
    j = i
    while j + 1 < len(fields) and fields[j + 1].type == f.type:
        j += 1
    if j + 1 < len(fields) and fields[j + 1].type == want:
        return [f"{table}.{fields[j + 1].name}"]
    j = i
    while j > 0 and fields[j - 1].type == f.type:
        j -= 1
    if j > 0 and fields[j - 1].type == want:
        return [f"{table}.{fields[j - 1].name}"]
    if want == "UNIT":
        if "MEINS" in names:
            return [f"{table}.MEINS"]
        return ["MARA.MEINS"] if "MATNR" in names and table != "MARA" else None
    cuky = [x.name for x in fields if x.type == "CUKY"]
    if cuky:
        return [f"{table}.{cuky[0]}"]
    for e in _graph()[0]:
        parent = frames.dictionary.table(e.parent) if e.child == table else None
        cuky = [x.name for x in parent.fields.values() if x.type == "CUKY"] if parent else []
        if cuky:
            return [f"{e.parent}.{cuky[0]}"]
    org = next((o for o in _ORG if o in names), None)
    return [f"{table}.{org}"] if org else None


def generated_specs(module: str, frames: TableFrames) -> list[dict[str, Any]]:
    """One spec per numeric field of every extracted table, from the DDIC. Peers share the
    field's unit or currency and a code column (material group, else type or org unit)."""
    covered = {s["value"][0] for s in SPECS}
    out = []
    for table, df in frames.frames.items():
        t = frames.dictionary.table(table)
        if t is None:
            continue
        fields = list(t.fields.values())
        names = {x.name for x in fields}
        code = (f"{table}.MATKL" if "MATKL" in names else "MARA.MATKL" if "MATNR" in names
                else next((f"{table}.{c}" for c in _CODE if c in names), None))
        for i, f in enumerate(fields):
            col = f"{table}.{f.name}"
            if (f.type not in ("QUAN", "CURR", "DEC") or f.key or col in covered or col not in df.columns
                    or (f.type == "DEC" and f.length >= 15)):  # DEC(15+) are timestamps
                continue
            ref = _reference(table, fields, i, frames)
            if ref is None:
                continue
            per = list(dict.fromkeys(([code] if code else []) + ref))
            if not per:
                continue
            out.append({"id": f"OUT-{table}-{f.name}", "module": module, "value": [col], "per": per,
                        "grain": table, "generated": True,
                        "label": f"{f.description or f.name} vs. records with the same {', '.join(per)}"})
    return out[:MAX_GENERATED]


def _judge(spec: dict, frames: TableFrames) -> dict | None:
    cols = spec["value"] + spec["per"] + list(spec.get("when", {}))
    try:
        built = frames.frame_for(cols, grain=spec["grain"])
    except ValueError:
        built = None
    if built is None or any(c not in built[0].columns for c in cols):
        return None  # a field the spec needs was not extracted
    df, _, key_cols = built
    for c, v in spec.get("when", {}).items():
        df = df[df[c].astype("string").str.strip() == v]
    value = sap_number(df[spec["value"][0]])
    if len(spec["value"]) > 1:
        value = value / sap_number(df[spec["value"][1]]).where(lambda d: d > 0)
    keys = df[spec["per"]].astype("string").apply(lambda s: s.str.strip()).fillna("")
    ok = value.gt(0) & keys.ne("").all(axis=1)
    if spec.get("generated") and ok.sum() < MIN_GROUP:
        return None  # an empty or unused field: nothing to say, and no row in the report
    logv = np.log10(value[ok])
    z = _modified_z(logv, [keys.loc[ok, c] for c in spec["per"]])
    median = value[ok].groupby([keys.loc[ok, c] for c in spec["per"]]).transform("median")
    size = value[ok].groupby([keys.loc[ok, c] for c in spec["per"]]).transform("size")
    ratio = value[ok] / median
    flagged = (z.abs() > THRESHOLD) & ((ratio >= MIN_FACTOR) | (ratio <= 1 / MIN_FACTOR))
    rk = record_keys(df.loc[flagged[flagged].index], key_cols)
    rows = [{"record_key": str(rk.at[i]), "value": round(float(value.at[i]), 4),
             "peer_median": round(float(median.at[i]), 4), "factor": float(f"{ratio.at[i]:.4g}"),
             "peers": int(size.at[i]), "group": {c: str(keys.at[i, c]) for c in spec["per"]}}
            for i in flagged[flagged].index]
    rows.sort(key=lambda r: -abs(np.log10(r["factor"])))  # furthest off first, below or above
    return {"label": spec["label"], "checked": int((size >= MIN_GROUP).sum()),
            "outliers": len(rows), "top": rows[:MAX_REPORTED]}


def _multivariate(table: str, specs: list[dict], frames: TableFrames) -> dict | None:
    """Robust Mahalanobis distance over up to MV_MAX_FIELDS correlated numeric fields of one
    table, in log10 space, on rows whose same-table unit and currency columns hold their most
    common value. Centre and covariance come from deterministic C-steps (refit on the 75 % of
    rows closest to the fit); distances are rescaled so their median matches chi-square and
    flagged above its 0.999 quantile or THRESHOLD squared, whichever is stricter.
    Each flagged row names the fields driving its distance."""
    df = frames.frames.get(table)
    if df is None:
        return None
    mine = [s for s in specs if s["grain"] == table and len(s["value"]) == 1 and s["value"][0] in df.columns]
    if len(mine) < 2:
        return None
    head = df[list(dict.fromkeys(
        [s["value"][0] for s in mine] + [c for s in mine for c in s["per"] if c in df.columns]
        + [f"{table}.{k}" for k in frames.dictionary.keys(table) if f"{table}.{k}" in df.columns]))].iloc[:MV_MAX_ROWS]
    logs = {}
    for s in mine:
        v = sap_number(head[s["value"][0]])
        if v.gt(0).sum() >= 5 * MIN_GROUP:
            logs[s["value"][0]] = np.log10(v.where(v > 0))
    if len(logs) < 2:
        return None
    corr = pd.DataFrame(logs).corr(min_periods=5 * MIN_GROUP).abs()
    corr = corr.mask(np.eye(len(corr), dtype=bool), 0.0)
    a, b = corr.stack().idxmax()
    if not corr.at[a, b] >= MV_MIN_CORR:
        return None
    chosen = [a, b]
    for c in corr.columns:  # greedy: add fields correlated with every field already chosen
        if len(chosen) < MV_MAX_FIELDS and c not in chosen and (corr.loc[chosen, c] >= MV_MIN_CORR).all():
            chosen.append(c)
    X = pd.DataFrame({c: logs[c] for c in chosen}).dropna()
    for s in mine:
        if s["value"][0] in chosen:
            for u in (u for u in s["per"] if u in head.columns and u.startswith(f"{table}.") and u.split(".")[1] not in _CODE + _ORG):
                ucol = head.loc[X.index, u].astype("string").str.strip()
                X = X[(ucol == ucol.mode().iat[0]).to_numpy()] if not ucol.dropna().empty else X
    if len(X) < 5 * MIN_GROUP:
        return None
    x, p = X.to_numpy(dtype=float), len(chosen)
    keep = np.ones(len(x), dtype=bool)
    mu, cov = np.median(x, axis=0), np.cov(x.T)
    for _ in range(10):
        inv = np.linalg.pinv(cov)
        z = x - mu
        d2 = np.einsum("ij,jk,ik->i", z, inv, z)
        new = d2 <= np.quantile(d2, 0.75)
        if (new == keep).all():
            break
        keep = new
        mu, cov = x[keep].mean(axis=0), np.cov(x[keep].T)
    inv = np.linalg.pinv(cov)
    z = x - mu
    d2 = np.einsum("ij,jk,ik->i", z, inv, z)
    d2 = d2 * CHI2_MEDIAN[p] / max(np.median(d2), 1e-12)
    flagged = np.flatnonzero(d2 > max(CHI2_999[p], THRESHOLD ** 2))  # as strict as the univariate |z| > 5
    contrib = z * (z @ inv)  # per-field share of each distance
    rk = record_keys(head.loc[X.index[flagged]], [f"{table}.{k}" for k in frames.dictionary.keys(table)
                                                   if f"{table}.{k}" in head.columns])
    rows: list[dict[str, Any]] = [{"record_key": str(rk.iat[n]), "distance": round(float(d2[i]), 2),
             "values": {c: round(float(10 ** x[i, j]), 4) for j, c in enumerate(chosen)},
             "drivers": dict(sorted(((c, round(float(contrib[i, j] / contrib[i].sum()), 3))
                                     for j, c in enumerate(chosen)), key=lambda kv: -float(kv[1])))}
            for n, i in enumerate(flagged)]
    rows.sort(key=lambda r: -float(r["distance"]))
    return {"label": f"Combination of {', '.join(chosen)} vs. other {table} records", "checked": len(x),
            "outliers": len(rows), "top": rows[:MAX_REPORTED]}


def find(module: str, frames: TableFrames) -> dict[str, dict]:
    out = {}
    specs = [s for s in SPECS if s["module"] == module] + generated_specs(module, frames)
    for spec in specs:
        res = _judge(spec, frames)
        if res is not None:
            out[spec["id"]] = res
    for table in frames.frames:
        res = _multivariate(table, specs, frames)
        if res is not None:
            out[f"OUT-MV-{table}"] = res
    return out
