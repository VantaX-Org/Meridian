"""Normalisation, database side: unit table, templates and word list loaded for a cleaning run, and the screens'
reads and writes (docs/phase2/W2-semantic-spec.md section 9). The engine stays pure in standardisers.py and
country_normalisers.py. Migration 213.

Sessions are sync and carry the tenant's RLS context; routes call through ``AsyncSession.run_sync``.
Errors: ValueError is a 400, LookupError a 404, ``Conflict`` a 409, ``Forbidden`` a 403.
"""
from __future__ import annotations

import json
import logging
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any

from sqlalchemy import text

from api.services.standardisers import (
    _ABBREVIATIONS, FIELD_SOURCES, PART_KINDS, Terms, parse_description, render_description, token_diff,
)

if TYPE_CHECKING:
    from api.services.country_normalisers import UnitTable
    from api.services.purge import Actor

logger = logging.getLogger("meridian.normalisation")

KINDS = ("synonym", "abbreviation", "noun", "unit", "stopword")
_NEEDS_PREFERRED = ("synonym", "abbreviation", "unit")
_UNIT_FIELDS = {"MEINS", "BSTME", "GEWEI", "VOLEH", "MEABM", "MEINH"}
_DESC_FIELDS = {"MAKTX"}
_CASES = ("upper", "title", "as_is")
LEARN_KEY = "normalise.learn_seq"


class Conflict(Exception):
    pass


class Forbidden(Exception):
    pass


@dataclass
class NormContext:
    units: "UnitTable | None"
    templates: list[dict]                  # active, most specific first
    terms: "dict[str, Terms]"              # language, or "language|material type" -> Terms
    language: str
    stats: dict = field(default_factory=dict)   # filled by the engine
    group_text: dict = field(default_factory=dict)   # SPRAS -> {MATKL: WGBEZ} from T023T


def _tenant(session, tenant_id: str) -> None:
    session.execute(text("SELECT set_config('app.tenant_id', :t, true)"), {"t": str(tenant_id)})


def _key(s: str) -> str:
    return " ".join(str(s).lower().split())


def _maktx_len() -> int:
    try:
        from sap.ddic import get_dictionary
        return int(get_dictionary("ecc6").field("MAKT", "MAKTX").length)  # type: ignore[union-attr]  # None is caught below
    except Exception:
        return 40


# ── Configuration of the system ──────────────────────────────────────────────────────────────────────────────────

def system_config(session, system_id: str | None, tables=("T006", "T006A", "T023T")) -> dict[str, list[dict]]:
    """The newest live snapshot of each table, as ``{table: rows}``; empty without a system."""
    if not system_id:
        return {}
    rows = session.execute(text(
        "SELECT DISTINCT ON (config_table) config_table, config_data FROM config_snapshots "
        "WHERE system_id = CAST(:s AS uuid) AND config_table = ANY(:t) "
        "ORDER BY config_table, (source = 'live') DESC, synced_at DESC"), {"s": str(system_id), "t": list(tables)})
    return {t: list(d or []) for t, d in rows}


def internal_units(session, tenant_id: str) -> frozenset[str]:
    """Every internal unit code of the tenant's systems; the built-in codes when no T006 was read."""
    _tenant(session, tenant_id)
    codes: set[str] = set()
    for (data,) in session.execute(text(
            "SELECT DISTINCT ON (system_id) config_data FROM config_snapshots WHERE tenant_id = CAST(:t AS uuid) "
            "AND config_table = 'T006' ORDER BY system_id, (source = 'live') DESC, synced_at DESC"), {"t": str(tenant_id)}):
        codes.update(str(r.get("MSEHI") or "").strip() for r in data or [])
    codes.discard("")
    if codes:
        return frozenset(codes)
    from api.services.standardisers import _UOM_MAP
    return frozenset(_UOM_MAP.values())


# ── The cleaning run ─────────────────────────────────────────────────────────────────────────────────────────────

def _terms_of(rows: list, builtin: bool) -> Terms:
    pref: dict[str, str] = {}
    abbr: dict[str, str] = {}
    nouns: set[str] = set()
    stop: set[str] = set()
    for kind, key, preferred in rows:
        if kind == "synonym" and preferred:
            pref[key] = preferred
        elif kind == "abbreviation" and preferred:
            abbr[key] = preferred
        elif kind == "noun":
            nouns.add(key)
        elif kind == "stopword":
            stop.add(key)
    if builtin:
        for p, a in _ABBREVIATIONS:
            abbr.setdefault(p, a)
    return Terms(pref, abbr, frozenset(nouns), frozenset(stop))


def load_context(session, tenant_id: str, system_id: str | None) -> NormContext:
    """Active templates and active words only. Without any stored word of a kind the built-in words apply, so a
    tenant that was never seeded behaves as before; once seeded, a retired built-in word stops applying."""
    from api.services.country_normalisers import unit_table

    _tenant(session, tenant_id)
    t = {"t": str(tenant_id)}
    rows = session.execute(text(
        "SELECT kind, language, material_type, term_key, preferred, status FROM normalisation_terms "
        "WHERE tenant_id = CAST(:t AS uuid)"), t).fetchall()
    has = {r[0] for r in rows}
    active = [r for r in rows if r[5] == "active"]
    synonyms = {r[3]: r[4] for r in active if r[0] == "unit" and r[4]} if "unit" in has else None
    config = system_config(session, system_id)
    units = unit_table(config, synonyms)

    tpls = [dict(r._mapping) for r in session.execute(text(
        "SELECT id::text AS id, name, material_type, material_group, language, version, body "
        "FROM description_templates WHERE tenant_id = CAST(:t AS uuid) AND state = 'active'"), t)]
    tpls.sort(key=lambda x: (-int(bool(x["material_type"])), -int(x["material_group"] is not None)))

    builtin = "abbreviation" not in has
    langs = {r[1] for r in active} | {x["language"] for x in tpls} | {"E"}
    terms: dict[str, Terms] = {}
    for lang in langs:
        base = [(r[0], r[3], r[4]) for r in active if r[1] == lang and r[2] == ""]
        terms[lang] = _terms_of(base, builtin)
        for mt in {r[2] for r in active if r[1] == lang and r[2]}:
            terms[f"{lang}|{mt}"] = _terms_of(base + [(r[0], r[3], r[4]) for r in active
                                                      if r[1] == lang and r[2] == mt], builtin)
    group_text: dict[str, dict[str, str]] = {}
    for r in config.get("T023T") or []:
        group_text.setdefault(str(r.get("SPRAS") or "E").strip(), {})[str(r.get("MATKL") or "").strip()] = \
            str(r.get("WGBEZ") or "").strip()
    return NormContext(units, tpls, terms, "E", {}, group_text)


def template_for(templates: list[dict], material_type: str, material_group: str | None, language: str) -> dict | None:
    """The most specific active template: type and group, then type, then the group of the default, then the default."""
    best, score = None, -1
    for t in templates:
        if t["language"] != language:
            continue
        if t["material_type"] not in ("", material_type or ""):
            continue
        if t["material_group"] not in (None, material_group):
            continue
        s = 2 * int(bool(t["material_type"])) + int(t["material_group"] is not None)
        if s > score:
            best, score = t, s
    return best


def save_run(session, tenant_id: str, version_id: str, object_type: str, stats: dict) -> None:
    _tenant(session, tenant_id)
    session.execute(text(
        "INSERT INTO normalisation_runs (tenant_id, version_id, object_type, summary) "
        "VALUES (CAST(:t AS uuid), CAST(:v AS uuid), :o, CAST(:s AS jsonb)) "
        "ON CONFLICT (tenant_id, version_id, object_type) DO UPDATE SET summary = EXCLUDED.summary, created_at = now()"),
        {"t": str(tenant_id), "v": str(version_id), "o": object_type, "s": json.dumps(stats, default=int)})


def conformance(session, tenant_id: str, version_id: str | None, object_type: str) -> dict | None:
    _tenant(session, tenant_id)
    row = session.execute(text(
        "SELECT version_id::text, object_type, summary, created_at FROM normalisation_runs "
        "WHERE tenant_id = CAST(:t AS uuid) AND object_type = :o AND (CAST(:v AS text) IS NULL OR version_id::text = :v) "
        "ORDER BY created_at DESC LIMIT 1"), {"t": str(tenant_id), "o": object_type, "v": version_id}).fetchone()
    if not row:
        return None
    return {"version_id": row[0], "object_type": row[1], "summary": row[2], "created_at": row[3].isoformat()}


# ── The word list ────────────────────────────────────────────────────────────────────────────────────────────────

_TERM_COLS = ("id::text AS id, kind, language, material_type, term, preferred, status, origin, support, against, "
              "conflict, impact_n, proposed_by_label, decided_by_label, decided_at")


def _term(r) -> dict:
    d = dict(r._mapping)
    d["decided_at"] = d["decided_at"].isoformat() if d.get("decided_at") else None
    return d


def list_terms(session, tenant_id: str, *, kind: str | None = None, status: str | None = None,
               language: str | None = None, q: str | None = None, limit: int = 50, after: str | None = None) -> dict:
    _tenant(session, tenant_id)
    limit = max(1, min(int(limit), 200))
    p = {"t": str(tenant_id), "k": kind, "s": status, "l": language, "q": f"%{_key(q)}%" if q else None,
         "a": after, "n": limit + 1}
    rows = session.execute(text(f"""
        SELECT {_TERM_COLS}, term_key FROM normalisation_terms
         WHERE tenant_id = CAST(:t AS uuid)
           AND (CAST(:k AS text) IS NULL OR kind = :k) AND (CAST(:s AS text) IS NULL OR status = :s)
           AND (CAST(:l AS text) IS NULL OR language = :l)
           AND (CAST(:q AS text) IS NULL OR term_key LIKE :q OR lower(COALESCE(preferred, '')) LIKE :q)
           AND (CAST(:a AS text) IS NULL OR (term_key, id::text) > (SELECT x.term_key, x.id::text
                                                                      FROM normalisation_terms x WHERE x.id::text = :a))
         ORDER BY term_key, id::text LIMIT :n"""), p).fetchall()
    items = [_term(r) for r in rows[:limit]]
    for i in items:
        i.pop("term_key", None)
    nxt = items[-1]["id"] if len(rows) > limit and items else None
    proposed = session.execute(text("SELECT count(*) FROM normalisation_terms WHERE tenant_id = CAST(:t AS uuid) "
                                    "AND status = 'proposed'"), {"t": str(tenant_id)}).scalar()
    return {"items": items, "next": nxt, "proposed": int(proposed or 0)}


def _flag_conflicts(session, tenant_id: str) -> None:
    """A variant that two live words map to different phrases is a conflict on both rows."""
    live = ("tenant_id = CAST(:t AS uuid) AND status IN ('proposed', 'active') AND preferred IS NOT NULL")
    grp = (f"SELECT kind, language, material_type, term_key FROM normalisation_terms WHERE {live} "
           "GROUP BY 1, 2, 3, 4 HAVING count(DISTINCT lower(preferred)) > 1")
    p = {"t": str(tenant_id)}
    session.execute(text(f"UPDATE normalisation_terms t SET conflict = true, updated_at = now() WHERE t.tenant_id = "
                         f"CAST(:t AS uuid) AND t.status IN ('proposed', 'active') AND NOT t.conflict AND EXISTS "
                         f"(SELECT 1 FROM ({grp}) g WHERE g.kind = t.kind AND g.language = t.language "
                         f"AND g.material_type = t.material_type AND g.term_key = t.term_key)"), p)
    session.execute(text(f"UPDATE normalisation_terms t SET conflict = false, updated_at = now() WHERE t.tenant_id = "
                         f"CAST(:t AS uuid) AND t.conflict AND NOT EXISTS "
                         f"(SELECT 1 FROM ({grp}) g WHERE g.kind = t.kind AND g.language = t.language "
                         f"AND g.material_type = t.material_type AND g.term_key = t.term_key "
                         f"AND t.status IN ('proposed', 'active'))"), p)


def propose_term(session, tenant_id: str, body: dict, actor: "Actor") -> dict:
    _tenant(session, tenant_id)
    kind = body.get("kind")
    if kind not in KINDS:
        raise ValueError(f"kind must be one of {', '.join(KINDS)}")
    term = " ".join(str(body.get("term") or "").split())
    if not term:
        raise ValueError("term is required")
    preferred = " ".join(str(body.get("preferred") or "").split()) or None
    if kind in _NEEDS_PREFERRED and not preferred:
        raise ValueError(f"a {kind} needs a preferred value")
    if kind not in _NEEDS_PREFERRED:
        preferred = None
    if kind == "unit" and preferred not in internal_units(session, tenant_id):
        raise ValueError("a unit word must map to an internal unit code of the system")
    language = str(body.get("language") or "E").upper()
    mtype = str(body.get("material_type") or "")
    dup = session.execute(text(
        "SELECT 1 FROM normalisation_terms WHERE tenant_id = CAST(:t AS uuid) AND kind = :k AND language = :l "
        "AND material_type = :m AND term_key = :tk AND COALESCE(preferred, '') = :p AND status IN ('proposed', 'active')"),
        {"t": str(tenant_id), "k": kind, "l": language, "m": mtype, "tk": _key(term), "p": preferred or ""}).fetchone()
    if dup:
        raise Conflict("this word already exists")
    row = session.execute(text(f"""
        INSERT INTO normalisation_terms (tenant_id, kind, language, material_type, term, term_key, preferred, status,
                                         origin, proposed_by, proposed_by_label)
        VALUES (CAST(:t AS uuid), :k, :l, :m, :term, :tk, :p, 'proposed', 'steward', CAST(:u AS uuid), :ul)
        RETURNING {_TERM_COLS}"""),
        {"t": str(tenant_id), "k": kind, "l": language, "m": mtype, "term": term, "tk": _key(term), "p": preferred,
         "u": _uuid(actor.user_id), "ul": actor.email}).fetchone()
    _flag_conflicts(session, tenant_id)
    return _term(row)


def _uuid(v) -> str | None:
    import uuid
    try:
        return str(uuid.UUID(str(v))) if v else None
    except ValueError:
        return None


def decide_terms(session, tenant_id: str, ids: list[str], decision: str, actor: "Actor") -> dict:
    _tenant(session, tenant_id)
    if decision not in ("activate", "reject", "retire"):
        raise ValueError("decision must be activate, reject or retire")
    if not 1 <= len(ids) <= 200:
        raise ValueError("ids must hold 1 to 200 entries")
    want = {"activate": ("proposed", "active"), "reject": ("proposed", "rejected"), "retire": ("active", "retired")}[decision]
    me = _uuid(actor.user_id)
    updated, skipped = 0, []
    for i in ids:
        r = session.execute(text(
            "SELECT status, origin, proposed_by::text, conflict FROM normalisation_terms "
            "WHERE tenant_id = CAST(:t AS uuid) AND id::text = :i FOR UPDATE"), {"t": str(tenant_id), "i": str(i)}).fetchone()
        if not r:
            skipped.append({"id": i, "reason": "not_found"})
        elif r[0] != want[0]:
            skipped.append({"id": i, "reason": "wrong_state"})
        elif decision == "activate" and r[1] == "steward" and r[2] and r[2] == me:
            skipped.append({"id": i, "reason": "own_proposal"})
        elif decision == "activate" and r[3]:
            skipped.append({"id": i, "reason": "conflict"})
        else:
            session.execute(text(
                "UPDATE normalisation_terms SET status = :s, decided_by = CAST(:u AS uuid), decided_by_label = :ul, "
                "decided_at = now(), updated_at = now() WHERE tenant_id = CAST(:t AS uuid) AND id::text = :i"),
                {"t": str(tenant_id), "i": str(i), "s": want[1], "u": me, "ul": actor.email})
            updated += 1
    _flag_conflicts(session, tenant_id)
    return {"updated": updated, "skipped": skipped}


# ── Description templates ────────────────────────────────────────────────────────────────────────────────────────

_TPL_COLS = ("id::text AS id, name, material_type, material_group, language, version, state, body, note, "
             "created_by_label, approved_by_label, approved_at")


def _tpl(r) -> dict:
    d = dict(r._mapping)
    d["approved_at"] = d["approved_at"].isoformat() if d.get("approved_at") else None
    return d


def validate_template_body(body: Any) -> dict:
    """The stored form of a template body; ValueError names the first problem."""
    if not isinstance(body, dict) or not isinstance(body.get("parts"), list) or not body["parts"]:
        raise ValueError("a template needs at least one part")
    ceiling = _maktx_len()
    parts = []
    for p in body["parts"]:
        kind = p.get("part") if isinstance(p, dict) else None
        if kind not in PART_KINDS:
            raise ValueError(f"part must be one of {', '.join(PART_KINDS)}")
        src = p.get("source") or "token"
        if kind != "literal" and src != "token" and src not in FIELD_SOURCES:
            raise ValueError(f"source {src} is not available; use token or one of {', '.join(FIELD_SOURCES)}")
        item = {"part": kind, "source": "literal" if kind == "literal" else src,
                "required": bool(p.get("required", kind == "noun"))}
        if kind == "literal":
            if not str(p.get("value") or "").strip():
                raise ValueError("a literal part needs a value")
            item["value"] = str(p["value"]).strip()
        if p.get("unit"):
            item["unit"] = str(p["unit"])[:8]
        parts.append(item)
    case = body.get("case", "upper")
    if case not in _CASES:
        raise ValueError(f"case must be one of {', '.join(_CASES)}")
    try:
        max_len = int(body.get("max_len") or ceiling)
    except (TypeError, ValueError):
        raise ValueError("max_len must be a number") from None
    if not 1 <= max_len <= ceiling:
        raise ValueError(f"max_len must be between 1 and {ceiling}, the length of MAKT.MAKTX")
    sep = body.get("separator", " ")
    if not isinstance(sep, str) or len(sep) > 3:
        raise ValueError("separator must be at most 3 characters")
    return {"parts": parts, "separator": sep, "case": case, "abbreviate": bool(body.get("abbreviate", True)),
            "max_len": max_len}


def list_templates(session, tenant_id: str, state: str | None = None) -> list[dict]:
    _tenant(session, tenant_id)
    return [_tpl(r) for r in session.execute(text(
        f"SELECT {_TPL_COLS} FROM description_templates WHERE tenant_id = CAST(:t AS uuid) "
        "AND (CAST(:s AS text) IS NULL OR state = :s) ORDER BY material_type, COALESCE(material_group, ''), language, version DESC"),
        {"t": str(tenant_id), "s": state})]


def save_template(session, tenant_id: str, body: dict, actor: "Actor", template_id: str | None = None) -> dict:
    _tenant(session, tenant_id)
    p = {"t": str(tenant_id)}
    if template_id is None:
        stored = validate_template_body(body.get("body"))
        mt, mg, lang = str(body.get("material_type") or ""), body.get("material_group") or None, str(body.get("language") or "E").upper()
        if not str(body.get("name") or "").strip():
            raise ValueError("name is required")
        ver = session.execute(text(
            "SELECT COALESCE(max(version), 0) + 1 FROM description_templates WHERE tenant_id = CAST(:t AS uuid) "
            "AND material_type = :m AND COALESCE(material_group, '') = COALESCE(:g, '') AND language = :l"),
            {**p, "m": mt, "g": mg, "l": lang}).scalar()
        r = session.execute(text(f"""
            INSERT INTO description_templates (tenant_id, name, material_type, material_group, language, version, body,
                   state, note, created_by, created_by_label)
            VALUES (CAST(:t AS uuid), :n, :m, :g, :l, :v, CAST(:b AS jsonb), 'draft', :note, CAST(:u AS uuid), :ul)
            RETURNING {_TPL_COLS}"""),
            {**p, "n": body["name"].strip(), "m": mt, "g": mg, "l": lang, "v": ver, "b": json.dumps(stored),
             "note": body.get("note"), "u": _uuid(actor.user_id), "ul": actor.email}).fetchone()
        return _tpl(r)
    cur = session.execute(text("SELECT state FROM description_templates WHERE tenant_id = CAST(:t AS uuid) "
                               "AND id::text = :i FOR UPDATE"), {**p, "i": template_id}).fetchone()
    if not cur:
        raise LookupError("template not found")
    if cur[0] != "draft":
        raise Conflict("only a draft can be edited; make a new version")
    new_body = validate_template_body(body["body"]) if body.get("body") is not None else None
    r = session.execute(text(f"""
        UPDATE description_templates SET name = COALESCE(:n, name), body = COALESCE(CAST(:b AS jsonb), body),
               note = COALESCE(:note, note), updated_at = now()
         WHERE tenant_id = CAST(:t AS uuid) AND id::text = :i RETURNING {_TPL_COLS}"""),
        {**p, "i": template_id, "n": (body.get("name") or None), "b": json.dumps(new_body) if new_body else None,
         "note": body.get("note")}).fetchone()
    return _tpl(r)


def transition_template(session, tenant_id: str, template_id: str, to: str, actor: "Actor") -> dict:
    """draft to in_review, back to draft, in_review to active (a different person; the previous active version of the
    scope retires), active to retired. The role check is the route's (checks.lifecycle.TRANSITIONS)."""
    from checks.lifecycle import TRANSITIONS

    _tenant(session, tenant_id)
    p = {"t": str(tenant_id), "i": template_id}
    r = session.execute(text(
        "SELECT state, created_by::text, material_type, material_group, language FROM description_templates "
        "WHERE tenant_id = CAST(:t AS uuid) AND id::text = :i FOR UPDATE"), p).fetchone()
    if not r:
        raise LookupError("template not found")
    if (r[0], to) not in TRANSITIONS:
        raise Conflict(f"a template in {r[0]} cannot move to {to}")
    me = _uuid(actor.user_id)
    if to == "active" and r[1] and r[1] == me:
        raise Forbidden("the author of a template cannot approve it")
    if to == "active":
        session.execute(text(
            "UPDATE description_templates SET state = 'retired', updated_at = now() WHERE tenant_id = CAST(:t AS uuid) "
            "AND state = 'active' AND material_type = :m AND COALESCE(material_group, '') = COALESCE(:g, '') "
            "AND language = :l AND id::text <> :i"), {**p, "m": r[2], "g": r[3], "l": r[4]})
    row = session.execute(text(f"""
        UPDATE description_templates SET state = :to, updated_at = now(),
               approved_by = CASE WHEN :to = 'active' THEN CAST(:u AS uuid) ELSE approved_by END,
               approved_by_label = CASE WHEN :to = 'active' THEN :ul ELSE approved_by_label END,
               approved_at = CASE WHEN :to = 'active' THEN now() ELSE approved_at END
         WHERE tenant_id = CAST(:t AS uuid) AND id::text = :i RETURNING {_TPL_COLS}"""),
        {**p, "to": to, "u": me, "ul": actor.email}).fetchone()
    return _tpl(row)


# ── Reading descriptions from the newest sealed snapshot ─────────────────────────────────────────────────────────

def _newest_version(session, tenant_id: str, version_id: str | None) -> str | None:
    if version_id:
        return str(version_id)
    return session.execute(text(
        "SELECT version_id::text FROM snapshot_manifests WHERE tenant_id = CAST(:t AS uuid) "
        "ORDER BY sealed_at DESC LIMIT 1"), {"t": str(tenant_id)}).scalar()


def _maktx_rows(session, tenant_id: str, version_id: str | None, language: str | None, limit: int,
                like: str | None = None, count_only: bool = False):
    """(MATNR, MAKTX) pairs, or a count, from MAKT of the version; None without a sealed MAKT."""
    from api.services import columnar

    vid = _newest_version(session, tenant_id, version_id)
    if not vid:
        return None
    try:
        with columnar.connect() as con:
            view = columnar.table_view(con, session, str(tenant_id), vid, "MAKT")
            cols = {r[0].upper().split(".")[-1]: r[0] for r in con.execute(f"DESCRIBE {view}").fetchall()}
            if "MAKTX" not in cols:
                return None
            q = lambda c: '"' + c.replace('"', '""') + '"'   # noqa: E731 (identifiers come from DESCRIBE)
            where, args = ["1 = 1"], []
            if language and "SPRAS" in cols:
                where.append(f"{q(cols['SPRAS'])} = ?")
                args.append(language)
            if like:
                where.append(f"regexp_matches(lower({q(cols['MAKTX'])}), ?)")
                args.append(like)
            if count_only:
                return con.execute(f"SELECT count(*) FROM {view} WHERE {' AND '.join(where)}", args).fetchone()[0]
            key = q(cols.get("MATNR", cols["MAKTX"]))
            return con.execute(f"SELECT {key}, {q(cols['MAKTX'])} FROM {view} WHERE {' AND '.join(where)} "
                               f"ORDER BY hash({key}) LIMIT ?", args + [int(limit)]).fetchall()
    except LookupError:
        return None


def preview_template(session, tenant_id: str, body: dict, version_id: str | None, sample: int = 20) -> list[dict]:
    """The template applied to a stable sample of MAKT descriptions of the newest sealed snapshot (or ``version_id``).
    Nothing is written. ``body`` holds the template body, ``material_type`` and ``language``."""
    _tenant(session, tenant_id)
    stored = validate_template_body(body.get("body") if "body" in body else body)
    lang = str(body.get("language") or "E").upper()
    mtype = str(body.get("material_type") or "")
    ctx = load_context(session, tenant_id, None)
    terms = ctx.terms.get(f"{lang}|{mtype}") or ctx.terms.get(lang) or Terms({}, {}, frozenset(), frozenset())
    rows = _maktx_rows(session, tenant_id, version_id, lang, max(1, min(int(sample), 50))) or []
    out = []
    for key, before in rows:
        parsed = parse_description(str(before or ""), stored, terms, None)
        r = render_description(stored, {}, parsed, terms, stored["max_len"])
        out.append({"record_key": str(key), "before": before, "after": r.text, "status": r.status,
                    "dropped": r.dropped, "unknown": r.unknown})
    return out


def term_impact(session, tenant_id: str, term_id: str) -> dict:
    """How many MAKT descriptions of the newest sealed snapshot contain a proposed word; one scan."""
    import re

    _tenant(session, tenant_id)
    r = session.execute(text("SELECT kind, term_key, language FROM normalisation_terms WHERE tenant_id = "
                             "CAST(:t AS uuid) AND id::text = :i"), {"t": str(tenant_id), "i": term_id}).fetchone()
    if not r:
        raise LookupError("word not found")
    if r[0] == "unit":
        return {"impact_n": None}
    pattern = r"\b" + r"\s+".join(re.escape(w) for w in r[1].split()) + r"\b"
    n = _maktx_rows(session, tenant_id, None, r[2], 0, like=pattern, count_only=True)
    if n is not None:
        session.execute(text("UPDATE normalisation_terms SET impact_n = :n, impact_at = now() WHERE tenant_id = "
                             "CAST(:t AS uuid) AND id::text = :i"), {"t": str(tenant_id), "i": term_id, "n": int(n)})
    return {"impact_n": n}


# ── Learning from steward decisions (section 9.5) ────────────────────────────────────────────────────────────────

def _subsequence(short: str, long: str) -> bool:
    it = iter("".join(c for c in long.lower() if c.isalnum()))
    return all(c in it for c in "".join(c for c in short.lower() if c.isalnum()))


def _classify(variant: str, steward: str) -> str:
    return "abbreviation" if len(steward) < len(variant) and _subsequence(steward, variant) else "synonym"


class _Counts:
    """Evidence per (variant key, phrase key), recomputed from everything on every run so a rerun changes nothing."""

    def __init__(self) -> None:
        self.d: dict[tuple[str, str], dict] = {}

    def hit(self, variant: str, phrase: str, kind: str | None, record: str, ref: Any, *, support: int = 0,
            against: int = 0) -> None:
        e = self.d.setdefault((_key(variant), _key(phrase)), {
            "term": variant, "preferred": phrase, "kind": kind, "support": 0, "against": 0, "records": set(), "refs": []})
        e["kind"] = e["kind"] or kind
        e["support"] += support
        e["against"] += against
        e["records"].add(record)
        if len(e["refs"]) < 20:
            e["refs"].append(ref)


def _sensitive(field_name: str) -> bool:
    from checks.profiling import is_sensitive
    table, _, name = field_name.rpartition(".")
    return is_sensitive(table or ("MAKT" if name.upper() == "MAKTX" else "MARA"), name.upper())


def _learn_ledger(session, tenant_id: str, counts: _Counts, internal: frozenset[str]) -> int:
    n = 0
    res = session.execute(text(
        "SELECT ledger_seq, field, value_before, value_after, record_key FROM decision_ledger "
        "WHERE tenant_id = CAST(:t AS uuid) AND decision = 'fix_value' AND value_before IS NOT NULL "
        "AND value_after IS NOT NULL AND field IS NOT NULL").execution_options(yield_per=5000), {"t": str(tenant_id)})
    for seq, fld, before, after, rk in res:
        name = str(fld).rpartition(".")[2].upper()
        if name not in _DESC_FIELDS | _UNIT_FIELDS or _sensitive(str(fld)):
            continue
        n += 1
        rec = str(rk or seq)
        if name in _UNIT_FIELDS:
            if after.strip() in internal and _key(before) != _key(after):
                counts.hit(before.strip(), after.strip(), "unit", rec, seq, support=1)
        else:
            for a, b in token_diff(before, after):
                counts.hit(a, b, _classify(a, b), rec, seq, support=1)
    return n


def _learn_cleaning(session, tenant_id: str, counts: _Counts, internal: frozenset[str]) -> int:
    n = 0
    res = session.execute(text(
        "SELECT a.action, a.metadata_, q.record_data_before, q.record_data_after, q.record_key, q.id::text, q.check_id "
        "FROM cleaning_audit a JOIN cleaning_queue q ON q.id = a.queue_id "
        "WHERE a.tenant_id = CAST(:t AS uuid) AND a.action IN ('approved', 'rejected') AND q.check_id LIKE 'NORM\\_%' "
        "AND q.record_data_after <> '{}'::jsonb").execution_options(yield_per=5000), {"t": str(tenant_id)})
    for action, meta, before_d, after_d, rk, qid, check in res:
        meta = meta or {}
        col = next(iter(before_d or {}), None)
        if not col:
            continue
        before = str((before_d or {}).get(col) or "")
        edited = (meta.get("edited") or {}).get(col)
        proposed = str(((meta.get("proposed") or after_d or {}).get(col)) or "")
        is_unit = check.startswith("NORM_UOM")
        used = [(before, proposed)] if is_unit else token_diff(before, proposed)
        n += 1
        for a, b in used:
            if action == "rejected":
                counts.hit(a, b, None, rk, qid, against=1)
            elif edited is not None and f" {_key(b)} " not in f" {_key(edited)} ":  # whole words: 'ss' is in 'stainless'
                counts.hit(a, b, None, rk, qid, against=1)
            else:
                counts.hit(a, b, None, rk, qid, support=1)
        if action == "approved" and edited is not None:
            if is_unit:
                if edited.strip() in internal and _key(proposed) != _key(edited):
                    counts.hit(proposed, edited.strip(), "unit", rk, qid, support=1)
            else:
                for a, b in token_diff(proposed, edited):
                    counts.hit(a, b, _classify(a, b), rk, qid, support=1)
    return n


def learn(session, tenant_id: str) -> dict:
    """Proposes words from what stewards typed and decided. Counts are recomputed from the ledger and the cleaning
    audit on every run, so a second run with nothing new changes nothing. A learned word is only ever proposed."""
    from api.config import settings

    _tenant(session, tenant_id)
    p = {"t": str(tenant_id)}
    seq = session.execute(text("SELECT COALESCE(max(ledger_seq), 0) FROM decision_ledger WHERE tenant_id = "
                               "CAST(:t AS uuid)"), p).scalar()
    at = session.execute(text("SELECT COALESCE(max(created_at)::text, '') FROM cleaning_audit WHERE tenant_id = "
                              "CAST(:t AS uuid)"), p).scalar()
    mark = {"seq": int(seq), "audit_at": at}
    cur = session.execute(text("SELECT value FROM tenant_settings WHERE tenant_id = CAST(:t AS uuid) AND key = :k"),
                          {**p, "k": LEARN_KEY}).scalar()
    if cur == mark:
        return {"status": "unchanged", "proposed": 0, "updated": 0}
    internal = internal_units(session, tenant_id)
    counts = _Counts()
    scanned = _learn_ledger(session, tenant_id, counts, internal) + _learn_cleaning(session, tenant_id, counts, internal)

    rows = session.execute(text(
        "SELECT id::text, term_key, lower(COALESCE(preferred, '')), status, origin FROM normalisation_terms "
        "WHERE tenant_id = CAST(:t AS uuid) AND preferred IS NOT NULL"), p).fetchall()
    existing: dict[tuple[str, str], list] = {}
    for r in rows:
        existing.setdefault((r[1], r[2]), []).append(r)
    updated = proposed = 0
    for key, e in counts.d.items():
        ev = json.dumps({"refs": e["refs"], "records": len(e["records"])}, default=str)
        hit = existing.get(key)
        if hit:
            for r in (x for x in hit if x[3] in ("proposed", "active")):
                session.execute(text(
                    "UPDATE normalisation_terms SET support = :s, against = :a, "
                    "evidence = evidence || CAST(:e AS jsonb), updated_at = now() WHERE tenant_id = CAST(:t AS uuid) "
                    "AND id::text = :i AND (support, against) IS DISTINCT FROM (:s, :a)"),
                    {**p, "i": r[0], "s": e["support"], "a": e["against"], "e": ev})
                updated += 1
            continue
        if (e["kind"] and e["support"] >= settings.glossary_min_support and len(e["records"]) >= 2
                and e["against"] <= e["support"] / 10):
            session.execute(text(
                "INSERT INTO normalisation_terms (tenant_id, kind, language, material_type, term, term_key, preferred, "
                "status, origin, support, against, evidence) VALUES (CAST(:t AS uuid), :k, 'E', '', :term, :tk, :pref, "
                "'proposed', 'learned', :s, :a, CAST(:e AS jsonb)) ON CONFLICT DO NOTHING"),
                {**p, "k": e["kind"], "term": e["term"], "tk": key[0], "pref": e["preferred"], "s": e["support"],
                 "a": e["against"], "e": ev})
            proposed += 1
    _flag_conflicts(session, tenant_id)
    _notify_disputed(session, tenant_id)
    session.execute(text(
        "INSERT INTO tenant_settings (tenant_id, key, value, updated_at) VALUES (CAST(:t AS uuid), :k, CAST(:v AS jsonb), now()) "
        "ON CONFLICT (tenant_id, key) DO UPDATE SET value = EXCLUDED.value, updated_at = now()"),
        {**p, "k": LEARN_KEY, "v": json.dumps(mark)})
    return {"status": "ok", "scanned": scanned, "proposed": proposed, "updated": updated}


def _notify_disputed(session, tenant_id: str) -> None:
    """An active learned word that stewards keep undoing: tell the owner once (the engine never retires it)."""
    rows = session.execute(text(
        "UPDATE normalisation_terms SET evidence = evidence || '{\"disputed_notified\": true}'::jsonb "
        "WHERE tenant_id = CAST(:t AS uuid) AND status = 'active' AND origin = 'learned' AND against > support / 4.0 "
        "AND NOT (evidence ? 'disputed_notified') RETURNING term"), {"t": str(tenant_id)}).fetchall()
    if not rows:
        return
    try:
        from api.services.notifications import create_notification_sync
        owner = session.execute(text(
            "SELECT owner_user_id::text FROM data_owners WHERE tenant_id = CAST(:t AS uuid) AND kind = 'object' "
            "AND lower(ref) IN ('material', 'mara') LIMIT 1"), {"t": str(tenant_id)}).scalar()
        for (term,) in rows:
            create_notification_sync(str(tenant_id), owner, "word_disputed", "A learned word is being undone",
                                     f"Stewards often change the result of the word '{term}'. Review it in the word list.",
                                     None, session)
    except Exception as e:  # a notification never fails the learning run
        logger.warning(f"word_disputed notification failed: {e}")


# ── Unit screen ──────────────────────────────────────────────────────────────────────────────────────────────────

def units_view(session, tenant_id: str, system_id: str | None) -> dict:
    """The units of the system (or the built-in set), their dimensions and the active unit words."""
    from api.services.country_normalisers import _ROLE_ISO, unit_table
    from api.services.standardisers import _UOM_MAP

    _tenant(session, tenant_id)
    config = system_config(session, system_id, ("T006", "T006A"))
    syn = list_terms(session, tenant_id, kind="unit", status="active", limit=200)["items"]
    ut = unit_table(config)
    if ut is None:
        return {"source": "built_in", "units": [{"code": c} for c in sorted(set(_UOM_MAP.values()))],
                "dimensions": [], "languages": ["E"], "synonyms": syn}
    t006 = {str(r.get("MSEHI") or "").strip(): r for r in config["T006"]}
    english: dict[str, str] = {}
    for r in config.get("T006A") or []:
        if str(r.get("SPRAS") or "").strip() == "E":
            english[str(r.get("MSEHI") or "").strip()] = str(r.get("MSEHT") or "").strip()
    ext: dict[str, set] = {}
    for lang, m in ut.external.items():
        for k, code in m.items():
            if code:
                ext.setdefault(code, set()).add(k)
    units: list[dict[str, Any]] = [{"code": c, "dimension": ut.dimension.get(c), "iso_code": str(t006[c].get("ISOCODE") or "").strip() or None,
              "primary": str(t006[c].get("PRIMARY") or "").strip().upper() == "X", "text": english.get(c),
              "external": sorted(ext.get(c, ()))} for c in sorted(ut.internal)]
    roles = {ut.dimension.get(p): role for role, iso in _ROLE_ISO.items() if (p := ut.iso_primary.get(iso))}
    dims: dict[str, int] = {}
    for u in units:
        if u["dimension"]:
            dims[u["dimension"]] = dims.get(u["dimension"], 0) + 1
    return {"source": "system", "units": units,
            "dimensions": [{"dimension": d, "role": roles.get(d), "units": n} for d, n in sorted(dims.items())],
            "languages": sorted(ut.external), "synonyms": syn}
