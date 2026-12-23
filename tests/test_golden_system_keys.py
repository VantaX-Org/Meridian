"""System-qualified golden keys: the same SAP key in two connected systems stays two golden records
and becomes a cross-system candidate pair."""

from __future__ import annotations

import uuid
from unittest.mock import MagicMock

import pandas as pd

import workers.celery_app  # noqa: F401 — registers tasks, avoids the mining import cycle

_ECC = {"system_id": "sys-ecc", "system_name": "ECC TEST"}
_S4 = {"system_id": "sys-s4", "system_name": "S4 TEST"}


def _frame(rows: list[tuple[str, str]]) -> pd.DataFrame:
    return pd.DataFrame({"BUT000.PARTNER": [k for k, _ in rows], "BUT000.NAME_ORG1": [n for _, n in rows],
                         "ADRC.COUNTRY": ["DE"] * len(rows), "ADRC.POST_CODE1": ["10115"] * len(rows)})


def test_pick_key_plain_for_first_system_qualified_for_second():
    from api.services.golden_keys import pick_key, plain, qualify

    owned = {"1000": {"NAME": {"value": "A", "source_system_id": "sys-ecc"}}}
    assert pick_key("1000", "sys-ecc", owned) == "1000"
    assert pick_key("1000", "sys-s4", owned) == qualify("1000", "sys-s4") == "1000@@sys-s4"
    assert pick_key("1000", "sys-s4", {**owned, "1000@@sys-s4": {}}) == "1000@@sys-s4"
    assert pick_key("1000", "sys-s4", {}) == "1000"  # nothing built yet
    assert pick_key("1000", None, owned) == "1000"  # upload with no system keeps today's behaviour
    assert plain("1000@@sys-s4") == plain("1000") == "1000"


def test_same_plain_key_across_systems_becomes_a_candidate_pair(monkeypatch):
    import api.services.match_engine as me
    from workers.tasks.run_match import match_frame, stack_systems

    ecc = _frame([("1000", "ALPHA TRADING GMBH")])
    s4 = _frame([("1000", "ALPHA TRADING GMBH"), ("2000", "OTHER LTD")])
    df, systems = stack_systems([(_ECC, ecc), (_S4, s4)])
    tid = str(uuid.uuid4())
    calls = []
    monkeypatch.setattr(me, "score_candidate_pair", lambda t, m, a, b, ida, idb, s, dry_run=False, sources=None:
                        calls.append((ida, idb, sources)) or {"auto_action": "queued"})
    seen = []

    def execute(sql, params=None):
        seen.append(params)
        return [("1000@@sys-s4",)] if "master_records" in str(sql) else []

    session = MagicMock()
    session.execute = execute
    assert match_frame(df, "business_partner", tid, session, systems=systems)["status"] == "complete"
    assert len(calls) == 1
    ida, idb, sources = calls[0]
    assert {ida, idb} == {"1000", "1000@@sys-s4"}
    assert [s["key"] for s in sources] == ["1000", "1000"]  # display keys stay the SAP key
    assert {s.get("record_key") for s in sources} == {None, "1000@@sys-s4"}
    assert any(p and p.get("tid") == tid and "keys" in p for p in seen)  # master lookup is tenant scoped


def test_same_key_without_a_qualified_golden_record_is_skipped(monkeypatch):
    import api.services.match_engine as me
    from workers.tasks.run_match import match_frame, stack_systems

    df, systems = stack_systems([(_ECC, _frame([("1000", "ALPHA TRADING GMBH")])),
                                 (_S4, _frame([("1000", "ALPHA TRADING GMBH")]))])
    calls = []
    monkeypatch.setattr(me, "score_candidate_pair", lambda *a, **k: calls.append(a) or {"auto_action": "queued"})
    session = MagicMock()
    session.execute.return_value = []
    match_frame(df, "business_partner", str(uuid.uuid4()), session, systems=systems)
    assert calls == []


def test_clusters_resolve_golden_heads_by_record_key():
    from api.routes.merge_explain import cross_system_clusters

    a = {"key": "1000", **_ECC, "text": "X"}
    b = {"key": "1000", **_S4, "text": "X", "record_key": "1000@@sys-s4"}
    pairs = [{"id": "p", "total": 0.95, "sources": [a, b], "open": True, "same_cluster": False}]
    clusters, _ = cross_system_clusters(pairs, {"1000": "g1", "1000@@sys-s4": "g2"})
    assert sorted(m["golden_record_id"] for m in clusters[0]["members"]) == ["g1", "g2"]
    assert clusters[0]["merged"] is False


def test_build_uses_qualified_key_for_second_system():
    import asyncio

    from workers.tasks.build_golden_records import _master_key

    owner = {"sap_object_key": "1000", "source_contributions": {"N": {"source_system_id": "sys-ecc"}}}

    async def execute(sql, params=None):
        assert params["t"] == "tid"  # tenant scoped
        return MagicMock(all=lambda: [(owner["sap_object_key"], owner["source_contributions"])])

    db = MagicMock()
    db.execute = execute
    assert asyncio.run(_master_key(db, "tid", "business_partner", "1000", "sys-s4")) == "1000@@sys-s4"
    assert asyncio.run(_master_key(db, "tid", "business_partner", "1000", "sys-ecc")) == "1000"


# --- wave 2, lane B: key objects, shift and target_key (docs/phase2/W2-semantic-spec.md section 8.9) -------------------

def test_existing_functions_unchanged():
    from api.services.golden_keys import contribution_systems, pick_key, plain, qualify

    assert qualify("1000", "s") == "1000@@s" and plain("1000@@s") == "1000" and plain("1000") == "1000"
    assert contribution_systems({"A": {"source_system_id": "x"}, "B": {"value": 1}, "C": 3}) == {"x"}
    assert pick_key("1000", None, {"1000": {}}) == "1000"
    assert pick_key("1000", "b", {"1000": {"N": {"source_system_id": "a"}}}) == "1000@@b"


def test_split_round_trips_qualify():
    from api.services.golden_keys import qualify, split

    assert split(qualify("0000001000", "sys-1")) == ("0000001000", "sys-1")
    assert split("1000") == ("1000", None)


def test_shift_offset_keeps_padding_and_length():
    from api.services.golden_keys import shift

    assert shift("0000001000", "offset", {"offset": 9000000}, 10) == "0009001000"
    assert shift("0000001000", "offset", {"offset": 10**10}, 10) is None  # longer than the field
    assert shift("AB1000", "offset", {"offset": 5}, 10) is None  # letters
    assert shift("AB1000", "keep", {}, 10) == "AB1000"
    assert shift("0000001000", "renumber_internal", {}, 10) is None  # SAP assigns it
    assert shift("0000001000", "external_range", {"range": "05", "offset": 1}, 10) == "0000001001"


def test_target_key_override_wins_over_rule():
    from api.services.golden_keys import target_key

    rules = {"s1": {"": {"strategy": "offset", "params": {"offset": 10000}}}}
    assert target_key("0000000042@@s1", None, rules, {}, length=10) == ("0000010042", "rule:offset")
    ov = {("s1", "0000000042"): {"action": "map_to_existing", "target_key": "0000000007"}}
    assert target_key("0000000042@@s1", None, rules, ov, length=10) == ("0000000007", "override:map_to_existing")
    assert target_key("0000000042", "s1", rules, {("s1", "0000000042"): {"action": "exclude"}}) == (None, "override:exclude")
    assert target_key("5", "s2", rules, {}) == (None, "none")


def test_key_objects_cite_only_dictionary_fields():
    from api.services.golden_keys import KEY_OBJECTS
    from sap.ddic import get_dictionary

    d = get_dictionary("ecc6")
    for o in KEY_OBJECTS.values():
        cited = [f"{o.table}.{o.key}", f"{o.table}.{o.group}", f"{o.table}.{o.created}",
                 f"{o.range_table}.{o.range_group}", f"{o.range_table}.{o.range_internal}", *o.identity]
        if o.range_external:
            cited.append(f"{o.range_table}.{o.range_external}")
        for seg, keys in o.segments.items():
            cited += [f"{seg}.{k}" for k in keys]
            cited.append(f"{seg}.{o.org_field[seg]}")
        for c in cited:
            assert d.resolve(c) is not None, c
