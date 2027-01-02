"""The load contract (api/services/migration/destinations.py): every destination states each of the ten stages of a
load as implemented, delegated to code that exists, or not applicable with a reason; the registry answers every
system type; target rules are chosen by registry, not by if/elif; one hash names an approved payload everywhere."""
from __future__ import annotations

import importlib
import inspect

import pytest

from api.services.migration import destinations as dst

NAMES = ("successfactors", "staging", "bapi", "ewm_file", "s4hana_cloud", "btp", "ariba", "concur", "fieldglass")


def _resolve(ref: str):
    parts = ref.split(".")
    for i in range(len(parts), 0, -1):
        try:
            obj = importlib.import_module(".".join(parts[:i]))
        except ImportError:
            continue
        for p in parts[i:]:
            obj = getattr(obj, p)
        return obj
    raise ImportError(ref)


def test_the_registry_holds_the_nine_destinations():
    assert tuple(dst.REGISTRY) == NAMES
    assert len({type(d) for d in dst.REGISTRY.values()}) == len(NAMES)


@pytest.mark.parametrize("name", NAMES)
def test_every_stage_is_implemented_delegated_or_not_applicable(name):
    d = dst.REGISTRY[name]
    for stage in dst.STAGES:
        v = d.stage(stage)
        if isinstance(v, dst.NotApplicable):
            assert len(v.reason) > 30, f"{name}.{stage}: say why it does not apply"
        elif isinstance(v, dst.Delegated):
            assert callable(_resolve(v.ref)), f"{name}.{stage}: {v.ref} does not resolve"
            assert v.note
        else:
            assert callable(v), f"{name}.{stage} is neither a method nor a marker"
    assert set(d.contract()) == set(dst.STAGES)


def test_the_base_class_sets_no_stage():
    """A destination that forgets a stage fails instead of inheriting a default."""
    assert not any(s in vars(dst.Destination) for s in dst.STAGES)

    class Forgot(dst.Destination):
        name = "forgot"
    with pytest.raises(AttributeError):
        Forgot.stage("undo")


@pytest.mark.parametrize("name", ["s4hana_cloud", "btp", "ariba", "concur", "fieldglass"])
def test_a_loading_destination_sends_through_the_gate_and_names_its_policy(name):
    from api.services.live_write_gate import POLICIES
    d = dst.REGISTRY[name]
    for stage in ("dry_run", "load", "reconcile"):
        assert d.implements(stage), f"{name}.{stage}"
    assert d.gate_kind in POLICIES
    assert "gate.opened(" in inspect.getsource(type(d).send)


@pytest.mark.parametrize("st,want", [("ecc", "staging"), ("s4hana_onprem", "staging"), ("ewm", "staging"),
                                     ("s4hana_cloud", "s4hana_cloud"), ("btp", "btp"), ("ariba", "ariba"),
                                     ("concur", "concur"), ("fieldglass", "fieldglass"),
                                     ("successfactors", "successfactors"), (None, "successfactors")])
def test_target_rules_follow_the_registry(st, want):
    assert dst.rules_for(st).name == want


@pytest.mark.parametrize("st,want", [("s4hana_cloud", "s4hana_cloud"), ("btp", "btp"), ("ariba", "ariba"),
                                     ("concur", "concur"), ("fieldglass", "fieldglass"), ("ecc", None),
                                     ("successfactors", None)])
def test_the_run_destination_of_a_system_type(st, want):
    got = dst.run_destination(st)
    assert (got.name if got else None) == want


def test_every_system_type_has_a_destination():
    from api.services.connectivity_manager import CLOUD_SYSTEM_TYPES, RFC_SYSTEM_TYPES
    for st in RFC_SYSTEM_TYPES + CLOUD_SYSTEM_TYPES:
        assert dst.for_system(st), st


def test_rule_sources_have_a_generator_and_a_check():
    from api.routes import sf_target_rules as tr
    sources = {d.rules_source for d in dst.REGISTRY.values() if d.rules_source}
    assert sources == set(tr.GENERATORS) == set(tr.CHECKS)
    assert tr.LAYOUT_HASH == {"ariba": "layouts:ariba-slp-2611", "concur": "layouts:concur-ups4-lib4-emp2021"}


def test_one_hash_names_a_payload_everywhere():
    from api.services.migration import load_ledger
    from sap import cloud_layouts, fieldglass, s4_load
    recs = {"B": [{"z": 1, "a": "x"}], "A": [{"k": None}]}
    h = cloud_layouts.records_hash(recs)
    assert s4_load.records_hash(recs) == fieldglass.records_hash(recs) == h
    assert all(d.hash(recs) == h for d in dst.REGISTRY.values())
    import hashlib
    assert hashlib.sha256(load_ledger.canonical(recs).encode()).hexdigest() == h


def test_a_stage_the_family_does_not_run_is_refused_with_where_or_why():
    from api.routes import loads
    with pytest.raises(dst.LoadRefused) as e:
        loads._stage(dst.get("successfactors"), "load")
    assert e.value.status == 409 and "run_move" in e.value.detail
    with pytest.raises(dst.LoadRefused) as e:
        loads._stage(dst.get("ewm_file"), "load")
    assert e.value.status == 422
    with pytest.raises(dst.LoadRefused) as e:
        dst.get("nowhere")
    assert e.value.status == 404
    loads._stage(dst.get("s4hana_cloud"), "load")  # implemented: no refusal


def test_the_staging_destination_registers_every_staging_path():
    from api.routes.staging_load import DEFAULT_PATH, PATHS

    paths = dst.REGISTRY["staging"].paths
    assert tuple(paths) == PATHS and DEFAULT_PATH in paths
    for name, v in paths.items():
        assert isinstance(v, dst.Delegated) and v.note, name
        assert callable(_resolve(v.ref)), f"staging path {name}: {v.ref} does not resolve"
