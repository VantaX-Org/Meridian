"""Value mapping by behaviour (docs/phase2/W3-process-spec.md section 11).

Two codes are alike when they behave alike. Configured behaviour: the share of equal attributes of the two
configuration rows (keys, descriptions and the client left out). Observed behaviour: a profile of each value from the
process evidence snapshot (share of documents, partners, amount bucket, organisational spread, follow-on rates).
Names stay a secondary signal (config_pairing keeps difflib for them). Profiles hold counts and shares only, never a
record value.
"""
from __future__ import annotations

import logging
from typing import Any, Optional

from sqlalchemy import text

logger = logging.getLogger(__name__)

MIN_ATTRIBUTES = 5
TOP_SHARES = 5
FLOW_OF: dict[str, Any] = {  # profile flow -> (item table, header table, item key, header key, value column, followers)
    "sales": ("VBAP", "VBAK", ("VBELN", "POSNR"), "VBELN", ("VBAK", "AUART"),
              {"delivered": ("LIPS", ("VGBEL", "VGPOS"), None), "billed": ("VBRP", ("AUBEL", "AUPOS"), None)}),
    "sales_item": ("VBAP", "VBAK", ("VBELN", "POSNR"), "VBELN", ("VBAP", "PSTYV"),
                   {"delivered": ("LIPS", ("VGBEL", "VGPOS"), None), "billed": ("VBRP", ("AUBEL", "AUPOS"), None)}),
    "delivery": ("LIPS", "LIKP", ("VBELN", "POSNR"), "VBELN", ("LIKP", "LFART"),
                 {"billed": ("VBRP", ("VGBEL", "VGPOS"), None)}),
    "purchase": ("EKPO", "EKKO", ("EBELN", "EBELP"), "EBELN", ("EKKO", "BSART"),
                 {"goods_receipt": ("EKBE", ("EBELN", "EBELP"), ("VGABE", "1")),
                  "invoice_receipt": ("EKBE", ("EBELN", "EBELP"), ("VGABE", "2"))}),
}

# The ten profiled fields. config_object / config_key: the configuration table the codes live in and its key field.
# header: the table that holds partner, date and context when the field sits on an item table.
FIELDS: tuple[dict, ...] = (
    {"field": "VBAK.AUART", "table": "VBAK", "name": "AUART", "config_object": "TVAK", "config_key": "AUART",
     "doc_key": ("VBELN",), "partner": "KUNNR", "amount": "NETWR", "date": "ERDAT",
     "context": ("VKORG", "VTWEG", "SPART"), "flow": "sales"},
    {"field": "EKKO.BSART", "table": "EKKO", "name": "BSART", "config_object": "T161", "config_key": "BSART",
     "doc_key": ("EBELN",), "partner": "LIFNR", "amount": None, "date": "BEDAT", "context": ("EKORG", "BUKRS"),
     "flow": "purchase"},
    {"field": "LIKP.LFART", "table": "LIKP", "name": "LFART", "config_object": "TVLK", "config_key": "LFART",
     "doc_key": ("VBELN",), "partner": "KUNNR", "amount": None, "date": "ERDAT", "context": (), "flow": "delivery"},
    {"field": "VBRK.FKART", "table": "VBRK", "name": "FKART", "config_object": "TVFK", "config_key": "FKART",
     "doc_key": ("VBELN",), "partner": "KUNAG", "amount": "NETWR", "date": "FKDAT", "context": ("BUKRS",),
     "flow": None},
    {"field": "BSIK.BLART", "table": "BSIK", "name": "BLART", "config_object": "T003", "config_key": "BLART",
     "doc_key": ("BUKRS", "BELNR", "GJAHR"), "partner": "LIFNR", "amount": "WRBTR", "date": "BUDAT",
     "context": ("BUKRS",), "flow": None},
    {"field": "BSID.BLART", "table": "BSID", "name": "BLART", "config_object": "T003", "config_key": "BLART",
     "doc_key": ("BUKRS", "BELNR", "GJAHR"), "partner": "KUNNR", "amount": "WRBTR", "date": "BUDAT",
     "context": ("BUKRS",), "flow": None},
    {"field": "BSIK.ZLSCH", "table": "BSIK", "name": "ZLSCH", "config_object": "T042Z", "config_key": "ZLSCH",
     "doc_key": ("BUKRS", "BELNR", "GJAHR"), "partner": "LIFNR", "amount": "WRBTR", "date": "BUDAT",
     "context": ("BUKRS",), "flow": None},
    {"field": "BSIK.ZTERM", "table": "BSIK", "name": "ZTERM", "config_object": "T052", "config_key": "ZTERM",
     "doc_key": ("BUKRS", "BELNR", "GJAHR"), "partner": "LIFNR", "amount": "WRBTR", "date": "BUDAT",
     "context": ("BUKRS",), "flow": None},
    {"field": "BSID.ZTERM", "table": "BSID", "name": "ZTERM", "config_object": "T052", "config_key": "ZTERM",
     "doc_key": ("BUKRS", "BELNR", "GJAHR"), "partner": "KUNNR", "amount": "WRBTR", "date": "BUDAT",
     "context": ("BUKRS",), "flow": None},
    {"field": "VBAP.PSTYV", "table": "VBAP", "name": "PSTYV", "config_object": "TVAP", "config_key": "PSTYV",
     "doc_key": ("VBELN", "POSNR"), "partner": "KUNNR", "amount": "NETWR", "date": "ERDAT",
     "context": ("VKORG", "VTWEG", "SPART"), "flow": "sales_item", "header": "VBAK", "header_key": "VBELN"},
)


def fields_for_config(config_object: str) -> list[dict]:
    return [f for f in FIELDS if f["config_object"] == config_object]


def dictionary_columns(spec: dict) -> list[str]:
    """Every TABLE.FIELD a profile of this field reads (the dictionary test resolves them)."""
    t, h = spec["table"], spec.get("header")
    cols = [f"{t}.{spec['name']}", *(f"{t}.{k}" for k in spec["doc_key"])]
    if spec["amount"]:
        cols.append(f"{t}.{spec['amount']}")
    for owner in (h or t,):
        cols += [f"{owner}.{spec['partner']}", f"{owner}.{spec['date']}", *(f"{owner}.{c}" for c in spec["context"])]
    if h:
        cols.append(f"{h}.{spec['header_key']}")
    if spec["flow"]:
        it, hd, ik, hk, (vt, vf), fol = FLOW_OF[spec["flow"]]
        cols += [f"{it}.{k}" for k in ik] + [f"{hd}.{hk}"]
        for ft, fk, cond in fol.values():
            cols += [f"{ft}.{k}" for k in fk] + ([f"{ft}.{cond[0]}"] if cond else [])
    return cols


# ---------------------------------------------------------------- similarity

def _norm(v: Any) -> str:
    s = str(v).strip().upper()
    return s.lstrip("0") or ("0" if s else "")


def configured_detail(a: dict, b: dict, skip: set[str]) -> tuple[float, int, list[str], list[str]]:
    """(score, attributes compared, names that agree, names that differ) over the attributes present on both sides."""
    skip = {s.upper() for s in skip}
    agree: list[str] = []
    differ: list[str] = []
    for k in sorted(set(a) & set(b)):
        if k.upper() in skip:
            continue
        (agree if _norm(a[k]) == _norm(b[k]) else differ).append(k)
    n = len(agree) + len(differ)
    return (round(len(agree) / n, 4) if n else 0.0), n, agree, differ


def configured_similarity(a: dict, b: dict, skip: set[str]) -> tuple[float, int]:
    """(score, attributes compared). Keys, descriptions and the client belong in ``skip``: they name a value, they
    do not describe how it behaves."""
    score, n, _, _ = configured_detail(a, b, skip)
    return score, n


def _tv(p: list[float], q: list[float]) -> float:
    """Total variation distance of two share vectors, the mass outside them counted as one more bin."""
    size = max(len(p), len(q))
    p, q = sorted(p, reverse=True) + [0.0] * (size - len(p)), sorted(q, reverse=True) + [0.0] * (size - len(q))
    rest = abs(max(0.0, 1 - sum(p)) - max(0.0, 1 - sum(q)))
    return min(1.0, 0.5 * (sum(abs(x - y) for x, y in zip(p, q)) + rest))


def observed_similarity(a: dict, b: dict) -> tuple[float, list[dict]]:
    """Mean of the per-feature similarities over the features both profiles have: one minus the absolute difference
    for rates and shares, one minus the total variation distance for distributions."""
    detail: list[dict] = []

    def add(name: str, sim: float) -> None:
        detail.append({"feature": name, "similarity": round(max(0.0, min(1.0, sim)), 4)})

    if a.get("share") is not None and b.get("share") is not None:
        add("share", 1 - abs(float(a["share"]) - float(b["share"])))
    if a.get("amount_quartiles") and b.get("amount_quartiles"):
        add("amount_quartiles", 1 - _tv(a["amount_quartiles"], b["amount_quartiles"]))
    for f in sorted(set(a.get("context") or {}) & set(b.get("context") or {})):
        add(f"context.{f}", 1 - _tv(a["context"][f], b["context"][f]))
    for f in sorted(set(a.get("flow") or {}) & set(b.get("flow") or {})):
        add(f"flow.{f}", 1 - abs(float(a["flow"][f]) - float(b["flow"][f])))
    if not detail:
        return 0.0, []
    return round(sum(d["similarity"] for d in detail) / len(detail), 4), detail


# ---------------------------------------------------------------- build (stage "value_behaviour")

def _c(table: str, field: str) -> str:
    return f'"{table}.{field}"'


def _num(expr: str) -> str:
    return f"abs(TRY_CAST(CAST({expr} AS VARCHAR) AS DOUBLE))"


def _date(expr: str) -> str:
    return (f"CAST(COALESCE(try_strptime(CAST({expr} AS VARCHAR), '%Y%m%d'), "
            f"try_strptime(CAST({expr} AS VARCHAR), '%Y-%m-%d')) AS DATE)")


def _cols(con, view: str) -> set[str]:
    return {r[0] for r in con.execute(f"DESCRIBE {view}").fetchall()}


def _base_sql(spec: dict, views: dict[str, str], have: dict[str, set[str]]) -> Optional[tuple[str, list[str]]]:
    """SELECT v, dk, pr, amt, d, c_<ctx>... for the field, plus the context columns that exist."""
    t, h = spec["table"], spec.get("header")
    if t not in views or (h and h not in views):
        return None
    need = [_c(t, spec["name"]).strip('"'), *(f"{t}.{k}" for k in spec["doc_key"])]
    if not set(need) <= have[t]:
        return None
    owner = h or t
    ctx = [c for c in spec["context"] if f"{owner}.{c}" in have[owner]]
    pr = f"trim({_c(owner, spec['partner'])})" if f"{owner}.{spec['partner']}" in have[owner] else "CAST(NULL AS VARCHAR)"
    dt = _date(_c(owner, spec["date"])) if f"{owner}.{spec['date']}" in have[owner] else "CAST(NULL AS DATE)"
    amt = (_num(_c(t, spec["amount"])) if spec["amount"] and f"{t}.{spec['amount']}" in have[t]
           else "CAST(NULL AS DOUBLE)")
    dk = " || '|' || ".join(f"trim({_c(t, k)})" for k in spec["doc_key"])
    cs = "".join(f", trim({_c(owner, c)}) AS c_{c}" for c in ctx)
    src = f"FROM {views[t]}" if not h else (
        f"FROM {views[t]} JOIN {views[h]} ON trim({_c(t, spec['header_key'])}) = trim({_c(h, spec['header_key'])})")
    return (f"SELECT trim({_c(t, spec['name'])}) AS v, {dk} AS dk, {pr} AS pr, {amt} AS amt, {dt} AS d{cs} {src}", ctx)


def _top(counts: dict[str, int]) -> list[float]:
    tot = sum(counts.values())
    return [round(c / tot, 6) for c in sorted(counts.values(), reverse=True)[:TOP_SHARES]] if tot else []


def _flow_rates(con, spec: dict, views: dict[str, str], have: dict[str, set[str]]) -> dict[str, dict[str, float]]:
    """value -> {follow-on name: share of items}. A follower whose table was not read is left out."""
    if not spec["flow"]:
        return {}
    it, hd, ik, hk, (vt, vf), followers = FLOW_OF[spec["flow"]]
    if it not in views or hd not in views:
        return {}
    items = f"{views[it]} i JOIN {views[hd]} h ON trim(i.{_c(it, hk)}) = trim(h.{_c(hd, hk)})"
    vcol = f"{'i' if vt == it else 'h'}.{_c(vt, vf)}"
    joins, picks = "", []
    for n, (name, (ft, fk, cond)) in enumerate(followers.items()):
        if ft not in views or not all(f"{ft}.{k}" in have[ft] for k in fk):
            continue
        where = f" WHERE trim({_c(ft, cond[0])}) = '{cond[1]}'" if cond else ""
        sel = ", ".join(f"trim({_c(ft, k)}) AS k{j}" for j, k in enumerate(fk))
        on = " AND ".join(f"trim(i.{_c(it, k)}) = f{n}.k{j}" for j, k in enumerate(ik))
        joins += f" LEFT JOIN (SELECT DISTINCT {sel} FROM {views[ft]}{where}) f{n} ON {on}"
        picks.append((name, f"count(f{n}.k0)"))
    if not picks:
        return {}
    sql = (f"SELECT trim({vcol}) AS v, count(*) AS n, " + ", ".join(p for _, p in picks)
           + f" FROM {items}{joins} GROUP BY 1")
    out: dict[str, dict[str, float]] = {}
    for row in con.execute(sql).fetchall():
        if row[0] and row[1]:
            out[row[0]] = {name: round(row[2 + i] / row[1], 6) for i, (name, _) in enumerate(picks)}
    return out


def profile_field(con, spec: dict, views: dict[str, str], min_records: int) -> tuple[list[dict], Optional[str]]:
    """Profile rows of one field, or ([], reason)."""
    have = {t: _cols(con, v) for t, v in views.items()}
    built = _base_sql(spec, views, have)
    if built is None:
        return [], "table or field was not read"
    sql, ctx = built
    con.execute(f"CREATE OR REPLACE TEMP VIEW vb_base AS {sql}")
    total = con.execute("SELECT count(DISTINCT dk) FROM vb_base WHERE v <> ''").fetchone()[0] or 0
    if not total:
        return [], "no documents"
    base = {r[0]: r for r in con.execute(
        "SELECT v, count(DISTINCT dk), count(DISTINCT pr), min(d), max(d) FROM vb_base WHERE v <> '' GROUP BY v"
    ).fetchall()}
    keep = [v for v, r in base.items() if r[1] >= min_records]
    if not keep:
        return [], "no value reaches the minimum number of documents"
    q = con.execute("SELECT quantile_cont(amt, [0.25, 0.5, 0.75]) FROM vb_base WHERE amt IS NOT NULL").fetchone()[0]
    buckets: dict[str, list[int]] = {}
    if q:
        for v, b, n in con.execute(
                "SELECT v, CASE WHEN amt <= ? THEN 0 WHEN amt <= ? THEN 1 WHEN amt <= ? THEN 2 ELSE 3 END, count(*) "
                "FROM vb_base WHERE amt IS NOT NULL AND v <> '' GROUP BY 1, 2", list(q)).fetchall():
            buckets.setdefault(v, [0, 0, 0, 0])[b] += n
    context: dict[str, dict[str, dict[str, int]]] = {}
    for c in ctx:
        for v, k, n in con.execute(f"SELECT v, c_{c}, count(*) FROM vb_base WHERE v <> '' GROUP BY 1, 2").fetchall():
            context.setdefault(v, {}).setdefault(c, {})[str(k)] = n
    flow = _flow_rates(con, spec, views, have)
    rows = []
    for v in sorted(keep):
        r = base[v]
        feats: dict[str, Any] = {"share": round(r[1] / total, 6)}
        if v in buckets:
            tot = sum(buckets[v])
            feats["amount_quartiles"] = [round(x / tot, 6) for x in buckets[v]]
        if v in context:
            feats["context"] = {c: _top(counts) for c, counts in context[v].items()}
        if v in flow:
            feats["flow"] = flow[v]
        rows.append({"field": spec["field"], "value": v, "documents": int(r[1]), "share": feats["share"],
                     "partners": int(r[2]), "first_at": r[3], "last_at": r[4], "features": feats})
    return rows, None


def build(con, session, run: dict) -> dict:
    """Stage "value_behaviour": one profile per value of each profiled field. A value with fewer than
    rule_mining.min_records documents has no profile."""
    import json

    from api.services import automation_settings, process_evidence

    tenant_id = str(run["tenant_id"])
    min_records = int(automation_settings.load_sync(session, tenant_id)["rule_mining"]["min_records"])
    session.execute(text("DELETE FROM value_behaviour_profiles WHERE tenant_id = CAST(:t AS uuid) "
                         "AND evidence_run_id = CAST(:r AS uuid)"), {"t": tenant_id, "r": str(run["id"])})
    tables = sorted({s["table"] for s in FIELDS} | {s["header"] for s in FIELDS if s.get("header")}
                    | {t for s in FIELDS if s["flow"] for t in (FLOW_OF[s["flow"]][0], FLOW_OF[s["flow"]][1],
                       *(f[0] for f in FLOW_OF[s["flow"]][5].values()))})
    views = process_evidence.views(con, session, run, tables)
    coverage = run.get("coverage") or {}
    views = {t: v for t, v in views.items() if (coverage.get(t) or {}).get("status") in ("ok", "partial")}
    written, skipped = 0, {}
    ins = text("INSERT INTO value_behaviour_profiles (tenant_id, system_id, evidence_run_id, field, value, documents, "
               "share, partners, first_at, last_at, features) VALUES (CAST(:t AS uuid), CAST(:s AS uuid), "
               "CAST(:r AS uuid), :field, :value, :documents, :share, :partners, :first_at, :last_at, "
               "CAST(:features AS jsonb))")
    for spec in FIELDS:
        rows, why = profile_field(con, spec, views, min_records)
        if why:
            skipped[spec["field"]] = why
            continue
        session.execute(ins, [{"t": tenant_id, "s": str(run["system_id"]), "r": str(run["id"]),
                               **{k: r[k] for k in ("field", "value", "documents", "share", "partners", "first_at",
                                                    "last_at")}, "features": json.dumps(r["features"])}
                              for r in rows])
        written += len(rows)
    return {"rows": written, "fields": len(FIELDS) - len(skipped), "skipped": skipped, "min_records": min_records}


# ---------------------------------------------------------------- reads used by config_pairing

def profiles(session, system_id: Optional[str]) -> tuple[dict[str, dict[str, dict]], Optional[str]]:
    """({field: {normalised value: features}}, evidence run id) of the system's newest evidence run that holds
    profiles; ({}, None) when there is none (a baseline target has no system)."""
    if not system_id:
        return {}, None
    run = session.execute(text(
        "SELECT r.id::text FROM process_evidence_runs r WHERE r.system_id = CAST(:s AS uuid) "
        "AND r.tenant_id = CAST(current_setting('app.tenant_id') AS uuid) AND r.status IN ('done', 'partial') "
        "AND EXISTS (SELECT 1 FROM value_behaviour_profiles p WHERE p.evidence_run_id = r.id) "
        "ORDER BY r.finished_at DESC NULLS LAST LIMIT 1"), {"s": system_id}).scalar()
    if run is None:
        return {}, None
    out: dict[str, dict[str, dict]] = {}
    for f, v, feats in session.execute(text(
            "SELECT field, value, features FROM value_behaviour_profiles WHERE evidence_run_id = CAST(:r AS uuid) "
            "AND tenant_id = CAST(current_setting('app.tenant_id') AS uuid)"), {"r": run}).fetchall():
        out.setdefault(f, {})[_norm(v)] = feats
    return out, run


def compare(session, tenant_id: str, source_id: str, field: str | None = None) -> dict:
    """Pairs that have a behaviour score: behaviour matches, and key or name matches with their behaviour check."""
    from api.services import config_pairing as cp

    t, _, by_obj, runs = cp.compare_full(session, source_id)
    items = []
    for obj, rows in by_obj.items():
        for r in rows:
            if r.behaviour_score is None and r.status != "behaviour_match":
                continue
            name = f"{obj}.{r.field}" if r.field else obj
            if field and field not in (name, obj):
                continue
            items.append({"field": name, "source_value": r.source_value or r.source_key,
                          "target_value": r.target_value or r.target_key, "basis": r.basis,
                          "behaviour_score": r.behaviour_score, "attributes_compared": r.attributes_compared,
                          "conflict": r.conflict, "detail": r.behaviour_detail})
    return {"target": {"system_id": t.system_id, "label": t.label, "baseline": t.baseline},
            "observed": bool(runs.get("source") and runs.get("target")), "items": items}


def propose(session, tenant_id: str, source_id: str, min_score: float = 0.85) -> dict:
    """Behaviour matches at or above ``min_score`` become proposed value maps; same-name-different-behaviour pairs
    become steward queue items. Key and name matches are proposed by config_pairing.propose."""
    from api.services import config_pairing as cp

    out = cp.propose(session, tenant_id, source_id, bases=("behaviour",), min_behaviour=float(min_score))
    return {"proposed": out["proposed"], "skipped": out["skipped"], "conflicts": out["conflicts"]}
