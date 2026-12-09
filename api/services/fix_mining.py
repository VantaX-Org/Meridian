"""Rule mining from fixes: when stewards keep entering the same value for the same field, propose the rule.

The values stewards type through POST /work/decide (action ``edit``) land as remediation items with
``proposal_source = 'steward'``, the field, the record's value at the time and the new value (an undo deletes them
again). ``mine`` groups them by object, field and new value; a group of at least ``min_records`` records (the tenant's
automation setting ``rule_mining.min_records``, default 25) whose old values share one pattern becomes a learned-rule
proposal in the existing review flow (api/routes/learned_rules.py):

  every old value blank             -> kind ``null``: a null_check on the field
  every old value the same value X  -> kind ``invalid_value``: a regex_check that rejects exactly X

Either proposal carries the new value as its ``fix_value`` (a steward-authored default, medium confidence in
checks/auto_fix.py) and the evidence: the record count, up to five sample record keys, the first and last fix and who
made them. Mixed old values are no pattern and propose nothing. Proposals are always ``pending``: a person approves
them; nothing is enabled here. Deterministic; no LLM.

More kinds are mined from the old -> new pairs of one field, each with a share below 1.0 that becomes the proposal's
confidence. The stored ``kind`` stays inside the existing CHECK (``format`` or ``invalid_value``); the specific shape is
``evidence.pattern``:

  trim / upper / lower / spaces  (``format``)  stewards strip, case-fold or collapse the value
  pad_zeros                      (``format``)  stewards left-pad a numeric code with zeros to one width
  prefix                         (``format``)  stewards put one constant prefix in front of the value
  value_map                      (``invalid_value``)  one old value is mostly corrected to one new value

The share of a format kind is measured over the edits the rule would flag (the old value is not already in the target
shape): the fraction of those a steward fixed exactly as the rule would. The edit feed carries only the field's own
old and new value, so a format derived from a different field of the same record is not mined here.
"""
from __future__ import annotations

import hashlib
import json
import re
from collections import defaultdict

from sqlalchemy import text

SAMPLE_KEYS = 5
MIN_SHARE = 1.0  # every old value must share the pattern (null / invalid_value)
FORMAT_MIN_SHARE = 0.95  # trim / case / pad / prefix: flagged edits fixed exactly as the rule would
MAP_MIN_SHARE = 0.8  # value_map: edits of one old value that agree on one new value

_EDITS_SQL = """
    SELECT i.module, i.field, i.proposed_value, i.current_value, i.record_key, i.updated_at,
           COALESCE(b.created_by_label, 'unknown') AS who
      FROM remediation_items i JOIN remediation_batches b ON b.id = i.batch_id AND b.tenant_id = i.tenant_id
     WHERE i.tenant_id = :t AND i.proposal_source = 'steward' AND i.field IS NOT NULL AND i.proposed_value IS NOT NULL
       AND i.field LIKE '%.%'
     ORDER BY i.module, i.field, i.proposed_value, i.updated_at"""


def _blank(v: str | None) -> bool:
    return v is None or str(v).strip() == ""


def pattern_of(old_values: list[str | None]) -> tuple[str, str | None] | None:
    """('null', None) when every old value is blank, ('invalid_value', X) when every one is X, else None."""
    if not old_values:
        return None
    if all(_blank(v) for v in old_values):
        return "null", None
    stripped = {str(v).strip() for v in old_values if not _blank(v)}
    if len(stripped) == 1 and not any(_blank(v) for v in old_values):
        return "invalid_value", stripped.pop()
    return None


def fingerprint(kind: str, field: str, bad: str | None) -> str:
    return hashlib.sha1(f"fixes|{kind}|{field}|{bad or ''}".encode()).hexdigest()[:16]


def body_of(kind: str, field: str, bad: str | None, new: str) -> dict:
    """The rule body a reviewer approves (api/routes/learned_rules.approve_sync adds the module and severity)."""
    if kind == "null":
        return {"check_class": "null_check", "field": field, "dimension": "completeness", "fix_value": new,
                "message": f"{field} is blank; stewards fill it with a standard value"}
    return {"check_class": "regex_check", "field": field, "dimension": "validity", "pattern": f"^(?!{re.escape(bad or '')}$)",
            "fix_value": new, "message": f"{field} holds a value stewards always correct"}


_COLLAPSE = re.compile(r"\s+")
# (name, transform, passing pattern: a value that matches already has the target shape, auto_fix step)
_TEXT_FORMATS = (
    ("trim", lambda v: v.strip(), r"^(?!\s)(?!.*\s$)", {"op": "strip"}),
    ("upper", lambda v: v.upper(), r"^[^a-z]*$", {"op": "upper"}),
    ("lower", lambda v: v.lower(), r"^[^A-Z]*$", {"op": "lower"}),
    ("spaces", lambda v: _COLLAPSE.sub(" ", v.strip()), r"^(?!\s)(?!.*\s$)(?!.*\s\s)", {"op": "collapse_spaces"}),
)


def _share(pairs: list[tuple[str, str]], fn) -> tuple[int, int]:
    """(fixed exactly as ``fn`` would, flagged by ``fn``) over the pairs: flagged = fn changes the old value."""
    flagged = [(o, n) for o, n in pairs if fn(o) != o]
    return sum(1 for o, n in flagged if fn(o) == n), len(flagged)


def format_patterns(pairs: list[tuple[str, str]], min_records: int, min_share: float = FORMAT_MIN_SHARE) -> list[dict]:
    """Format shapes the (old, new) pairs of one field support: ``{pattern, share, hits, flagged, regex, step}``.
    Blank old values (a null fill) and unchanged pairs are ignored."""
    pairs = [(o, n) for o, n in pairs if not _blank(o) and o != n]
    out: list[dict] = []

    def add(name: str, fn, regex: str, step: dict, **extra) -> None:
        hits, flagged = _share(pairs, fn)
        if hits >= min_records and flagged and hits / flagged >= min_share:
            out.append({"pattern": name, "share": round(hits / flagged, 4), "hits": hits, "flagged": flagged,
                        "regex": regex, "step": step, **extra})

    for name, fn, regex, step in _TEXT_FORMATS:
        add(name, fn, regex, step)
    by = {f["pattern"]: f for f in out}
    if "trim" in by and "spaces" in by and by["spaces"]["hits"] == by["trim"]["hits"]:
        out.remove(by["spaces"])  # collapsing inner spaces adds nothing over trimming
    # zero padding to one width: new is the old digit string left-padded with zeros
    widths: dict[int, int] = defaultdict(int)
    for o, n in pairs:
        o = o.strip()
        if o.isdigit() and n.isdigit() and len(n) > len(o) and n == o.zfill(len(n)):
            widths[len(n)] += 1
    if widths:
        w = max(sorted(widths), key=lambda k: widths[k])
        add("pad_zeros", lambda v, w=w: v.strip().zfill(w) if v.strip().isdigit() else v,
            rf"^\d{{{w}}}$", {"op": "pad_left", "width": w, "char": "0"}, width=w)
    # one constant prefix: new == prefix + old
    prefixes: dict[str, int] = defaultdict(int)
    for o, n in pairs:
        if n.endswith(o) and len(n) > len(o):
            prefixes[n[: len(n) - len(o)]] += 1
    if prefixes:
        pre = max(sorted(prefixes), key=lambda k: prefixes[k])
        add("prefix", lambda v, pre=pre: v if v.startswith(pre) else pre + v, "^" + re.escape(pre),
            {"op": "regex_replace", "pattern": "^", "repl": pre.replace("\\", "\\\\")}, prefix=pre)
    return out


def value_maps(pairs: list[tuple[str, str]], min_records: int, min_share: float = MAP_MIN_SHARE) -> list[dict]:
    """Old values (non-blank) whose edits mostly agree on one new value: ``{bad, new, share, hits, total}``."""
    by_old: dict[str, dict[str, int]] = defaultdict(lambda: defaultdict(int))
    for o, n in pairs:
        if not _blank(o) and o.strip() != n:
            by_old[o.strip()][n] += 1
    out = []
    for bad, news in sorted(by_old.items()):
        total = sum(news.values())
        new = max(sorted(news), key=lambda k: news[k])
        if total >= min_records and news[new] / total >= min_share:
            out.append({"bad": bad, "new": new, "share": round(news[new] / total, 4), "hits": news[new], "total": total})
    return out


def _format_body(field: str, f: dict) -> dict:
    conf = "high" if f["share"] >= 0.99 else "medium"
    return {"check_class": "regex_check", "field": field, "dimension": "validity", "pattern": f["regex"],
            "auto_fix": {"steps": [f["step"]], "confidence": conf},
            "message": f"{field} is not in the shape stewards always correct it to ({f['pattern']})"}


def _evidence(rows: list[dict], **extra) -> dict:
    return {"count": len(rows), "sample_keys": [e["record_key"] for e in rows[:SAMPLE_KEYS]],
            "first_at": rows[0]["updated_at"].isoformat() if rows[0]["updated_at"] else None,
            "last_at": rows[-1]["updated_at"].isoformat() if rows[-1]["updated_at"] else None,
            "who": sorted({e["who"] for e in rows}), **extra}


def _ordered(rows: list[dict]) -> list[dict]:
    return sorted(rows, key=lambda e: (e["updated_at"], e["record_key"]))


def share_candidates(edits: list[dict], min_records: int, taken: set[tuple] = frozenset()) -> list[dict]:
    """format and value_map proposals from the old -> new pairs of each (object, field); ``taken`` holds the
    (module, field, bad, new) of exact invalid_value proposals already made, so a value_map never repeats one."""
    fields: dict[tuple, dict[str, dict]] = defaultdict(dict)
    for e in edits:
        fields[(e["module"], e["field"])].setdefault(e["record_key"], e)  # first fix per record
    out = []
    for (module, field), by_key in sorted(fields.items()):
        rows = [e for e in by_key.values() if e["current_value"] is not None]
        pairs = [(str(e["current_value"]), str(e["proposed_value"])) for e in rows]
        for f in format_patterns(pairs, min_records):
            fits = _ordered([e for e in rows if not _blank(e["current_value"]) and e["current_value"] != e["proposed_value"]])
            out.append({"module": module, "field": field, "kind": "format", "table_name": field.split(".", 1)[0],
                        "fingerprint": fingerprint("format:" + f["pattern"], field, f.get("prefix") or str(f.get("width", ""))),
                        "body": _format_body(field, f), "support_rows": f["hits"], "confidence": f["share"],
                        "sample_keys": [e["record_key"] for e in fits[:SAMPLE_KEYS]],
                        "evidence": _evidence(fits, pattern=f["pattern"], share=f["share"], flagged=f["flagged"],
                                              fixed_as_rule=f["hits"])})
        for m in value_maps(pairs, min_records):
            if (module, field, m["bad"], m["new"]) in taken:
                continue
            hit = _ordered([e for e in rows if str(e["current_value"]).strip() == m["bad"] and e["proposed_value"] == m["new"]])
            body = body_of("invalid_value", field, m["bad"], m["new"])
            body["message"] = f"{field} holds {m['bad']!r}; stewards correct it to {m['new']!r} in {m['share']:.0%} of fixes"
            out.append({"module": module, "field": field, "kind": "invalid_value", "table_name": field.split(".", 1)[0],
                        "fingerprint": fingerprint("value_map", field, f"{m['bad']}>{m['new']}"), "body": body,
                        "support_rows": m["hits"], "confidence": m["share"],
                        "sample_keys": [e["record_key"] for e in hit[:SAMPLE_KEYS]],
                        "evidence": _evidence(hit, pattern="value_map", share=m["share"], fix_value=m["new"],
                                              invalid_value=m["bad"], edits_of_value=m["total"])})
    return out


def candidates(edits: list[dict], min_records: int) -> list[dict]:
    """The proposals the edits support: one per (object, field, new value) group with a shared pattern and at least
    ``min_records`` distinct records."""
    groups: dict[tuple, dict[str, dict]] = defaultdict(dict)
    for e in edits:
        groups[(e["module"], e["field"], e["proposed_value"])].setdefault(e["record_key"], e)  # first fix per record
    out = []
    for (module, field, new), by_key in sorted(groups.items()):
        if len(by_key) < min_records:
            continue
        found = pattern_of([e["current_value"] for e in by_key.values()])
        if found is None:
            continue
        kind, bad = found
        rows = sorted(by_key.values(), key=lambda e: (e["updated_at"], e["record_key"]))
        out.append({
            "module": module, "field": field, "kind": kind, "table_name": field.split(".", 1)[0],
            "fingerprint": fingerprint(kind, field, bad), "body": body_of(kind, field, bad, new),
            "support_rows": len(by_key), "confidence": MIN_SHARE,
            "sample_keys": [e["record_key"] for e in rows[:SAMPLE_KEYS]],
            "evidence": {"count": len(by_key), "sample_keys": [e["record_key"] for e in rows[:SAMPLE_KEYS]],
                         "first_at": rows[0]["updated_at"].isoformat() if rows[0]["updated_at"] else None,
                         "last_at": rows[-1]["updated_at"].isoformat() if rows[-1]["updated_at"] else None,
                         "who": sorted({e["who"] for e in rows}), "fix_value": new,
                         "pattern": "blank" if kind == "null" else "same invalid value",
                         "invalid_value": bad},
        })
    # an exact invalid_value proposal ignores the edits of the same old value that went elsewhere; where those exist
    # the value_map proposal (same rule, honest share) replaces it, otherwise the exact one stands
    exact = {(c["module"], c["field"], c["evidence"]["invalid_value"], c["evidence"]["fix_value"]) for c in out
             if c["kind"] == "invalid_value"}
    more = share_candidates(edits, min_records, set())
    mapped = {(c["module"], c["field"], c["evidence"]["invalid_value"], c["evidence"]["fix_value"]) for c in more
              if c["evidence"]["pattern"] == "value_map" and c["confidence"] < 1.0}
    out = [c for c in out if not (c["kind"] == "invalid_value"
           and (c["module"], c["field"], c["evidence"]["invalid_value"], c["evidence"]["fix_value"]) in mapped)]
    return out + [c for c in more if c["evidence"]["pattern"] != "value_map"
                  or (c["module"], c["field"], c["evidence"]["invalid_value"], c["evidence"]["fix_value"]) not in exact - mapped]


def mine(session, tenant_id: str, min_records: int | None = None) -> dict:
    """Write (or refresh, while still pending) one proposal per candidate. Returns the counts and the proposals.
    A proposal someone already approved or rejected is left as decided. The caller commits."""
    from api.services import automation_settings

    n = int(min_records or automation_settings.load_sync(session, tenant_id)["rule_mining"]["min_records"])
    edits = [dict(r) for r in session.execute(text(_EDITS_SQL), {"t": tenant_id}).mappings().all()]
    found = candidates(edits, n)
    created = refreshed = 0
    ids = []
    for c in found:
        row = session.execute(text("""
            INSERT INTO learned_rule_proposals (tenant_id, module, kind, table_name, field, fingerprint, body, confidence,
                                                support_rows, violations, sample_keys, source, evidence)
            VALUES (:t, :m, :k, :tbl, :f, :fp, CAST(:b AS jsonb), :c, :n, 0, CAST(:sk AS jsonb), 'fixes', CAST(:ev AS jsonb))
            ON CONFLICT (tenant_id, module, fingerprint) DO UPDATE
               SET body = EXCLUDED.body, confidence = EXCLUDED.confidence, support_rows = EXCLUDED.support_rows,
                   sample_keys = EXCLUDED.sample_keys,
                   evidence = EXCLUDED.evidence, updated_at = now()
             WHERE learned_rule_proposals.status = 'pending'
            RETURNING id::text, (xmax = 0) AS inserted"""),
            {"t": tenant_id, "m": c["module"], "k": c["kind"], "tbl": c["table_name"], "f": c["field"],
             "fp": c["fingerprint"], "b": json.dumps(c["body"]), "c": c["confidence"], "n": c["support_rows"],
             "sk": json.dumps(c["sample_keys"]), "ev": json.dumps(c["evidence"])}).fetchone()
        if row is None:
            continue  # already decided
        ids.append(row[0])
        created, refreshed = created + bool(row[1]), refreshed + (not row[1])
    return {"source": "fixes", "min_records": n, "edits": len(edits), "proposed": created, "refreshed": refreshed,
            "proposal_ids": ids}
