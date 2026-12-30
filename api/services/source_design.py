"""Persist and load a connected system's discovered design (live DDIC snapshot).

The discovery task (workers/tasks/run_discovery.py) stores what it reads here;
the check engine, extraction planner and migration analyser load it back as a
Dictionary overlay so every decision uses the source system's own definitions
(customer appends, Z tables, changed lengths) with provenance ``live``.
"""

from __future__ import annotations

import json
from dataclasses import replace
from typing import Optional

from sqlalchemy import text

from sap.ddic import Dictionary, Field, Table, dictionary_for_system, get_dictionary


def store_snapshot(session, tenant_id: str, system_id: str, snapshot_id: str, snap: dict) -> dict:
    """Write tables/domains of a ddic_reader.snapshot() result; return counts."""
    tables = snap.get("tables", {})
    for name, t in tables.items():
        session.execute(
            text("""
                INSERT INTO ddic_tables (tenant_id, snapshot_id, table_name, description, category,
                                         delivery_class, customer_table, field_count, definition)
                VALUES (:tid, :sid, :name, :desc, :cat, :dc, :cust, :n, CAST(:defn AS jsonb))
                ON CONFLICT (snapshot_id, table_name) DO UPDATE SET definition = EXCLUDED.definition,
                    field_count = EXCLUDED.field_count
            """),
            {"tid": tenant_id, "sid": snapshot_id, "name": name, "desc": t.get("description"),
             "cat": t.get("category"), "dc": t.get("delivery_class"), "cust": bool(t.get("customer_table")),
             "n": len(t.get("fields", [])),
             "defn": json.dumps({"fields": t.get("fields", []), "foreign_keys": t.get("foreign_keys", [])})},
        )
    for name, d in (snap.get("domains") or {}).items():
        session.execute(
            text("""
                INSERT INTO ddic_domains (tenant_id, snapshot_id, domain, fixed_values)
                VALUES (:tid, :sid, :dom, CAST(:fv AS jsonb))
                ON CONFLICT (snapshot_id, domain) DO UPDATE SET fixed_values = EXCLUDED.fixed_values
            """),
            {"tid": tenant_id, "sid": snapshot_id, "dom": name, "fv": json.dumps(d.get("fixed_values", []))},
        )
    customer_fields = sum(1 for t in tables.values() for f in t.get("fields", []) if f.get("customer_field"))
    return {"tables": len(tables), "customer_tables": len(snap.get("customer_tables") or []),
            "customer_fields": customer_fields}


def latest_snapshot_id(session, system_id: str) -> Optional[str]:
    row = session.execute(
        text("SELECT id FROM ddic_snapshots WHERE system_id = :sid AND status IN ('complete', 'partial') "
             "ORDER BY started_at DESC LIMIT 1"),
        {"sid": system_id},
    ).fetchone()
    return str(row[0]) if row else None


def load_overlay(session, snapshot_id: str) -> tuple[dict[str, dict], dict[str, dict]]:
    tables = {
        name: {"table": name, "description": desc, "category": cat, "delivery_class": dc,
               **(defn or {})}
        for name, desc, cat, dc, defn in session.execute(
            text("SELECT table_name, description, category, delivery_class, definition "
                 "FROM ddic_tables WHERE snapshot_id = :sid"),
            {"sid": snapshot_id},
        ).fetchall()
    }
    domains = {
        dom: {"domain": dom, "fixed_values": fv or []}
        for dom, fv in session.execute(
            text("SELECT domain, fixed_values FROM ddic_domains WHERE snapshot_id = :sid"),
            {"sid": snapshot_id},
        ).fetchall()
    }
    return tables, domains


def dictionary_for(session, system_id: Optional[str], system_type: Optional[str] = None) -> Dictionary:
    """SAP-standard dictionary for the system's release, overlaid with its live DDIC."""
    base = dictionary_for_system(system_type) if system_type else get_dictionary("s4hana")
    if not system_id:
        return base
    if system_type is None:
        row = session.execute(
            text("SELECT system_type, sap_product FROM sap_systems WHERE id = :sid"), {"sid": system_id}
        ).fetchone()
        if row:
            base = dictionary_for_system(row[1] if row[1] in ("ecc6", "s4hana") else row[0])
    snap = latest_snapshot_id(session, system_id)
    if snap:
        tables, domains = load_overlay(session, snap)
        if tables:
            base = base.overlay(tables, domains)
    from sap.sf_tables import with_tables
    base = with_tables(base, generated_definitions(session, system_id))  # SF: tables the dictionary does not map
    return with_learned(base, learned_fields(session, system_id))


def store_generated(session, tenant_id: str, system_id: str, definitions: dict[str, dict]) -> int:
    """Replace this system's generated SuccessFactors table definitions (sap/sf_tables.generate); returns the count."""
    session.execute(text("DELETE FROM sf_generated_tables WHERE system_id = :sid"), {"sid": str(system_id)})
    for name, d in definitions.items():
        session.execute(text(
            "INSERT INTO sf_generated_tables (tenant_id, system_id, set_name, definition) "
            "VALUES (:tid, :sid, :n, CAST(:d AS jsonb))"),
            {"tid": str(tenant_id), "sid": str(system_id), "n": name, "d": json.dumps(d)})
    return len(definitions)


def generated_definitions(session, system_id: Optional[str]) -> dict[str, dict]:
    """{set: definition} generated for this system; empty for a system that is not SF or not yet extracted."""
    if not system_id or session is None:
        return {}
    rows = session.execute(text("SELECT set_name, definition FROM sf_generated_tables WHERE system_id = :sid "
                                "ORDER BY set_name"), {"sid": str(system_id)}).fetchall()
    return {r[0]: r[1] for r in rows if isinstance(r[1], dict)}


LEARNED_KEY = "workbook_fields"  # tenant_settings: {system_id: {TABLE: {FIELD: "Entity.property"}}}


def learned_fields(session, system_id: str) -> dict[str, dict[str, str]]:
    """The fields target workbooks taught this system (api/services/migration/workbook.py learn)."""
    row = session.execute(text(
        "SELECT value -> :sid FROM tenant_settings WHERE key = :k "
        "AND CAST(tenant_id AS text) = current_setting('app.tenant_id', true)"),
        {"sid": str(system_id), "k": LEARNED_KEY}).fetchone()
    return (row[0] if row else None) or {}


def store_learned(session, system_id: str, learned: dict[str, dict[str, str]]) -> None:
    """Merge newly learned fields into the system's set. The caller commits."""
    if not learned:
        return
    merged = learned_fields(session, system_id)
    for table, fields in learned.items():
        merged[table] = {**merged.get(table, {}), **fields}
    session.execute(text(
        "INSERT INTO tenant_settings (tenant_id, key, value, updated_at) "
        "VALUES (CAST(current_setting('app.tenant_id') AS uuid), :k, "
        "jsonb_build_object(CAST(:sid AS text), CAST(:v AS jsonb)), now()) "
        "ON CONFLICT (tenant_id, key) DO UPDATE SET value = tenant_settings.value || EXCLUDED.value, updated_at = now()"),
        {"k": LEARNED_KEY, "sid": str(system_id), "v": json.dumps(merged)})


def with_learned(dictionary: Dictionary, learned: dict[str, dict[str, str]]) -> Dictionary:
    """A copy of the dictionary carrying the fields learned from workbooks (see learn).

    A learned field already in the table (read from the live DDIC) is marked as learned, so extraction asks for it.
    A SuccessFactors entity no table reads yet becomes a table of its own. An SAP table the dictionary does not
    know stays out until its definition is read from the system (ConnectivityManager.add_ddic_tables)."""
    tables = dict(dictionary.tables)
    for name, fields in (learned or {}).items():
        t = tables.get(name)
        if t is None:
            entities = {src.split(".", 1)[0] for src in fields.values()}
            if len(entities) != 1 or next(iter(entities)) == name:  # TABLE.FIELD: an SAP table with no DDIC yet
                continue
            keys = tuple(k for k in ("USER_ID", "PERSON_ID_EXTERNAL", "EXTERNAL_CODE", "CODE", "ID") if k in fields)
            t = Table(name, next(iter(entities)), {}, keys[:1], provenance="canonical:successfactors-workbook")
        # An SAP field is learned as "TABLE.FIELD" from DD03L; it has no entity, so it carries no source.
        new = {f: (replace(t.fields[f], provenance="workbook") if f in t.fields else
                   Field(name, f, f in t.keys, "STRING", 0, source=None if src == f"{name}.{f}" else src,
                         description=src.split(".", 1)[1], provenance="workbook"))
               for f, src in fields.items()}
        tables[name] = replace(t, fields={**t.fields, **new})
    return replace(dictionary, tables=tables)


async def live_config_for_version(db, version_id) -> tuple[str, dict[str, list]]:
    """(system_type, {config_table: rows}) of the system a version was extracted from.

    Uploads have no source system → ("ecc", {}) and callers fall back to the
    SAP-standard baseline, labelled as such.
    """
    row = (await db.execute(
        text("SELECT s.id, s.system_type FROM analysis_versions v "
             "JOIN sap_systems s ON s.id::text = v.metadata->>'system_id' WHERE v.id = :vid"),
        {"vid": str(version_id)},
    )).fetchone()
    if not row:
        return "ecc", {}
    rows = (await db.execute(
        text("SELECT config_table, config_data FROM config_snapshots WHERE system_id = :sid AND source = 'live'"),
        {"sid": row[0]},
    )).fetchall()
    return row[1], {t: d or [] for t, d in rows}
