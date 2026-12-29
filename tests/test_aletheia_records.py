"""Records to Meridian's own Aletheia engine sidecar (api/services/aletheia_records.py) and what comes back:
the per-object send switch, the record file, the object-access filter on fact-graph answers, the fact-graph
routes and Ask Meridian's fact-graph fallback. No engine and no database: the engine wrappers are faked."""
import asyncio
import json
import uuid
from types import SimpleNamespace

import pandas as pd
import pytest
from fastapi import HTTPException

from api.routes import aletheia_engine as routes
from api.services import aletheia_engine as engine
from api.services import aletheia_records as records
from api.services import assistant as a
from tests.test_assistant import FakeSources


def run(coro):
    return asyncio.run(coro)


def req(scope):
    return SimpleNamespace(state=SimpleNamespace(object_scope=scope))


MATERIAL_ONLY = frozenset({"material_master"})
TENANT = SimpleNamespace(id=uuid.UUID("0a0a0a0a-0000-4000-8000-00000000000a"))

PROOF = {
    "answer": "Material master MATNR=4711 has no material type; employee_central:PERNR=1001 shares the plant.",
    "epistemic_coverage": 0.8, "confidence": 0.9, "basis": "graph", "paths": [["a", "b"]],
    "facts_retrieved": [
        {"fact_id": "f1", "entity": "material_master:MATNR=4711", "attribute": "MTART", "value": None,
         "source": "extract", "version": 2, "verified_at": "2026-12-05"},
        {"fact_id": "f2", "entity": "employee_central:PERNR=1001", "attribute": "WERKS", "value": "1000",
         "source": "extract", "version": 2, "verified_at": "2026-12-05"},
    ],
    "derived_facts": [{"entity": "hcm:PERNR=1001", "attribute": "plant", "value": "1000"}],
}


@pytest.fixture
def rec_dir(tmp_path, monkeypatch):
    monkeypatch.setenv("ALETHEIA_RECORDS_DIR", str(tmp_path))
    monkeypatch.delenv("ALETHEIA_RECORD_SEND_OFF", raising=False)
    return tmp_path


# ── the send switch and the record file ──────────────────────────────────────

def test_send_is_on_for_every_object_by_default_including_sf_and_hcm(monkeypatch):
    monkeypatch.delenv("ALETHEIA_RECORD_SEND_OFF", raising=False)
    for m in ("material_master", "business_partner", "employee_central", "hcm"):
        assert records.send_enabled(m)
    monkeypatch.setenv("ALETHEIA_RECORD_SEND_OFF", "hcm, employee_central")
    assert not records.send_enabled("hcm") and not records.send_enabled("employee_central")
    assert records.send_enabled("material_master")


def test_nothing_is_written_when_not_configured(monkeypatch):
    monkeypatch.delenv("ALETHEIA_RECORDS_DIR", raising=False)
    out = records.write_run("t1", "v1", "material_master", [{"a": 1}], ["MATNR=1"])
    assert out["status"] == "skipped" and out["reason"] == "not_configured"


def test_write_run_writes_manifest_and_object_prefixed_records(rec_dir, monkeypatch):
    out = records.write_run("t1", "v1", "material_master", [{"MARA.MTART": "FERT"}, {"MARA.MTART": None}],
                            ["MATNR=1", "MATNR=2"], run_at="2026-12-05T10:00:00")
    assert out["status"] == "sent" and out["records"] == 2
    lines = [json.loads(x) for x in (rec_dir / "t1" / "material_master.jsonl").read_text().splitlines()]
    assert lines[0]["kind"] == "manifest" and lines[0]["tenant_id"] == "t1" and lines[0]["version_id"] == "v1"
    assert lines[0]["module"] == "material_master" and lines[0]["records"] == 2
    assert [x["record_key"] for x in lines[1:]] == ["material_master:MATNR=1", "material_master:MATNR=2"]
    assert lines[2]["values"] == {"MARA.MTART": None}
    assert records.sent("t1")[0]["version_id"] == "v1" and records.sent("t2") == []

    monkeypatch.setenv("ALETHEIA_RECORD_SEND_OFF", "material_master")
    assert records.write_run("t1", "v2", "material_master", [{}], ["k"])["reason"] == "switched_off"


def test_an_older_run_never_overwrites_a_newer_one(rec_dir):
    records.write_run("t1", "v2", "hcm", [{"x": 1}], ["PERNR=1"], run_at="2026-12-05T10:00:00")
    out = records.write_run("t1", "v1", "hcm", [{"x": 0}], ["PERNR=1"], run_at="2026-12-01T10:00:00")
    assert out["reason"] == "older_run"
    assert records.sent("t1")[0]["version_id"] == "v2"


def test_frame_rows_keys_records_as_the_check_engine_does():
    from workers.tasks.aletheia_records import frame_rows

    df = pd.DataFrame({"MARA.MATNR": ["000000000000004711"], "MARA.MTART": [None]})
    rows, keys = frame_rows(df, "material_master")
    assert rows == [{"MARA.MATNR": "000000000000004711", "MARA.MTART": None}]
    assert keys == ["MATNR=000000000000004711"]


# ── the object-access filter ─────────────────────────────────────────────────

def test_filter_drops_sf_and_hcm_facts_and_withholds_the_answer_for_a_material_only_caller():
    out = records.filter_proof(PROOF, MATERIAL_ONLY)
    assert [f["fact_id"] for f in out["facts_retrieved"]] == ["f1"]
    assert out["derived_facts"] == []
    assert out["withheld"] is True and out["answer"] is None and out["paths"] == []


def test_filter_keeps_everything_for_an_admin_and_for_a_caller_assigned_every_named_object():
    assert records.filter_proof(PROOF, None) == {**PROOF, "withheld": False}
    full = records.filter_proof(PROOF, frozenset({"material_master", "employee_central", "hcm"}))
    assert full["withheld"] is False and full["answer"] == PROOF["answer"] and len(full["facts_retrieved"]) == 2


def test_filter_withholds_an_answer_whose_text_names_a_foreign_object_even_with_clean_facts():
    proof = {"answer": "See employee_central for the plant.", "facts_retrieved": [PROOF["facts_retrieved"][0]]}
    assert records.filter_proof(proof, MATERIAL_ONLY)["withheld"] is True


def test_filter_items_drops_list_entries_naming_a_foreign_object():
    items = [{"query": "material_master:MATNR=1 type"}, {"query": "hcm:PERNR=1 plant"}, {"query": "plain"}]
    assert records.filter_items(items, MATERIAL_ONLY) == [items[0], items[2]]
    assert records.filter_items(items, None) == items


# ── the routes ───────────────────────────────────────────────────────────────

def test_chat_route_withholds_for_a_scoped_caller_and_answers_an_admin(monkeypatch):
    monkeypatch.setattr(engine, "chat", lambda t, q: {"available": True, "result": PROOF})
    scoped = run(routes.fact_graph_chat(req(MATERIAL_ONLY), q="what about 4711", module=None, tenant=TENANT))
    assert scoped["withheld"] == 1 and scoped["result"]["answer"] is None
    assert all("employee_central" not in f["entity"] for f in scoped["result"]["facts_retrieved"])
    admin = run(routes.fact_graph_chat(req(None), q="what about 4711", module=None, tenant=TENANT))
    assert admin["withheld"] == 0 and admin["result"]["answer"] == PROOF["answer"]


def test_chat_route_refuses_a_module_the_caller_is_not_assigned(monkeypatch):
    monkeypatch.setattr(engine, "chat", lambda t, q: {"available": True, "result": PROOF})
    with pytest.raises(HTTPException) as e:
        run(routes.fact_graph_chat(req(MATERIAL_ONLY), q="x", module="employee_central", tenant=TENANT))
    assert e.value.status_code == 403


def test_standing_route_filters_answers_and_counts_what_it_withheld(monkeypatch):
    answers = [{"query": "material_master:MATNR=1 type", "status": "withdrawn"},
               {"query": "hcm:PERNR=1 plant", "status": "stands"}]
    asked = []
    monkeypatch.setattr(engine, "standing", lambda t: asked.append(t) or {"available": True,
                                                                         "result": {"answers": answers, "withdrawn": 1}})
    out = run(routes.fact_graph_standing(req(MATERIAL_ONLY), tenant=TENANT))
    assert out["withheld"] == 1 and out["result"]["answers"] == [answers[0]]
    assert asked == [str(TENANT.id)]  # the engine is asked for the caller's tenant only
    monkeypatch.setattr(engine, "standing", lambda t: {"available": False, "reason": "not_configured"})
    assert run(routes.fact_graph_standing(req(None), tenant=TENANT))["available"] is False


def test_records_route_lists_only_assigned_objects(rec_dir):
    tenant = SimpleNamespace(id=uuid.uuid4())
    records.write_run(str(tenant.id), "v1", "material_master", [{"a": 1}], ["MATNR=1"])
    records.write_run(str(tenant.id), "v1", "hcm", [{"a": 1}], ["PERNR=1"])
    out = run(routes.fact_graph_records(req(MATERIAL_ONLY), tenant=tenant))
    assert [o["module"] for o in out["result"]["objects"]] == ["material_master"] and out["withheld"] == 1


def test_teach_needs_manage_rules_and_a_term(monkeypatch):
    route = next(r for r in routes.router.routes if getattr(r, "path", "") == "/api/v1/aletheia/fact-graph/teach")
    actions = [dict(zip(d.dependency.__code__.co_freevars, (c.cell_contents for c in d.dependency.__closure__ or ())))
               .get("action") for d in route.dependencies]
    assert actions == ["manage_rules"]
    with pytest.raises(HTTPException) as e:
        run(routes.fact_graph_teach(routes.TeachBody(term=" ", attribute="x"), tenant=TENANT))
    assert e.value.status_code == 422
    seen = []
    monkeypatch.setattr(engine, "teach", lambda tid, t, at, f: seen.append((tid, t, at, f)) or {"available": True,
                                                                                                 "result": {"ok": True}})
    out = run(routes.fact_graph_teach(routes.TeachBody(term="mat type", attribute="MTART"), tenant=TENANT))
    assert out["result"] == {"ok": True} and seen == [(str(TENANT.id), "mat type", "MTART", False)]


# ── Ask Meridian's fact-graph fallback ───────────────────────────────────────

class _Graph(FakeSources):
    """Ask Meridian's faked figures (which do not cover the question asked here) plus a fact graph that answers."""

    def __init__(self, proof):
        super().__init__()
        self.proof = proof

    async def fact_graph(self, question):
        return self.proof


@pytest.fixture
def no_model(monkeypatch):
    from llm import provider

    monkeypatch.setattr(provider, "llm_is_noop", lambda: True)

    async def _boom(*_a, **_k):
        raise AssertionError("fact-graph facts must never reach the language model")

    monkeypatch.setattr(a, "_phrase", _boom)


def _ask(src):
    return run(a.ask("Tell me a joke about penguins", None, None, src, str(uuid.uuid4())))


def test_fact_graph_answers_when_the_figures_do_not_with_its_facts_as_evidence(no_model):
    clean = records.filter_proof(PROOF, None)
    out = _ask(_Graph(clean))
    assert out["intent"] == "fact_graph" and out["answer"] == PROOF["answer"]
    assert any(f["source"].startswith("Aletheia fact graph, extract v2") for f in out["facts"])
    assert any(link["href"] == "/admin/engine" for link in out.get("links") or [])


def test_a_withheld_or_weak_fact_graph_answer_is_refused(no_model):
    assert _ask(_Graph(records.filter_proof(PROOF, MATERIAL_ONLY)))["intent"] == "refused"
    assert _ask(_Graph({**PROOF, "withheld": False, "confidence": 0.2}))["intent"] == "refused"


# ── tenant isolation of the record files and the engine tenant they feed ─────

def test_each_tenant_writes_and_reads_only_its_own_folder(rec_dir):
    records.write_run("ta", "va", "material_master", [{"a": 1}], ["MATNR=1"])
    records.write_run("tb", "vb", "material_master", [{"a": 2}], ["MATNR=2"])
    assert (rec_dir / "ta" / "material_master.jsonl").exists() and (rec_dir / "tb" / "material_master.jsonl").exists()
    assert [m["version_id"] for m in records.sent("ta")] == ["va"]
    assert [m["version_id"] for m in records.sent("tb")] == ["vb"]
    # a file of another tenant copied into A's folder is not listed as A's
    (rec_dir / "ta" / "stray.jsonl").write_text((rec_dir / "tb" / "material_master.jsonl").read_text())
    assert [m["version_id"] for m in records.sent("ta")] == ["va"]


def test_a_tenant_id_cannot_climb_out_of_the_records_folder(rec_dir):
    records.write_run("../ta", "v1", "material_master", [{"a": 1}], ["MATNR=1"])
    assert not (rec_dir.parent / "ta").exists()
    assert all(p.resolve().is_relative_to(rec_dir.resolve()) for p in rec_dir.rglob("*.jsonl"))


@pytest.mark.parametrize("tid", ["", None, "  ", "//"])
def test_records_refuse_a_call_without_a_tenant(rec_dir, tid):
    with pytest.raises(engine.NoTenant):
        records.write_run(tid, "v1", "material_master", [{"a": 1}], ["MATNR=1"])
    with pytest.raises(engine.NoTenant):
        records.sent(tid)
    with pytest.raises(engine.NoTenant):
        records.register_engine_tenant(tid)


DEFAULT_TID = "00000000-0000-0000-0000-000000000001"


def _legacy(rec_dir, tid, module, version="v0"):
    """A record file as releases before 0.0.858 wrote it: flat, at the top of the records directory."""
    path = rec_dir / f"{tid}__{module}.jsonl"
    path.write_text(json.dumps({"kind": "manifest", "tenant_id": tid, "module": module, "version_id": version,
                                "records": 1, "written_at": "2026-12-01T00:00:00+00:00"}) + "\n"
                    + json.dumps({"record_key": f"{module}:K=1", "module": module, "values": {"a": 1}}) + "\n")
    return path


def test_flat_pre_0_0_858_files_are_still_listed_until_re_sent(rec_dir):
    _legacy(rec_dir, DEFAULT_TID, "material_master")
    _legacy(rec_dir, "tb", "hcm")
    assert [m["module"] for m in records.sent(DEFAULT_TID)] == ["material_master"]
    assert [m["module"] for m in records.sent("tb")] == ["hcm"]


def test_the_first_send_moves_every_flat_file_of_the_tenant_into_its_folder(rec_dir):
    mm = _legacy(rec_dir, DEFAULT_TID, "material_master")
    bp = _legacy(rec_dir, DEFAULT_TID, "business_partner")
    other = _legacy(rec_dir, "tb", "hcm")
    records.write_run(DEFAULT_TID, "v1", "material_master", [{"a": 2}], ["MATNR=2"])
    folder = rec_dir / DEFAULT_TID
    assert not mm.exists() and not bp.exists() and other.exists()  # another tenant's file is left alone
    # the object not re-sent keeps its records, now in the folder its engine tenant reads
    kept = (folder / "business_partner.jsonl").read_text().splitlines()
    assert json.loads(kept[0])["version_id"] == "v0" and json.loads(kept[1])["record_key"] == "business_partner:K=1"
    assert json.loads((folder / "material_master.jsonl").read_text().splitlines()[0])["version_id"] == "v1"
    assert sorted(m["module"] for m in records.sent(DEFAULT_TID)) == ["business_partner", "material_master"]


def test_registering_moves_flat_files_before_pointing_the_engine_at_the_folder(rec_dir, monkeypatch):
    _legacy(rec_dir, DEFAULT_TID, "business_partner")
    seen = []

    def call(path, body=None, **k):
        seen.append(sorted(p.name for p in (rec_dir / DEFAULT_TID).glob("*.jsonl")))
        return {}

    monkeypatch.setattr(engine, "_call", call)
    assert records.register_engine_tenant(DEFAULT_TID)
    assert seen == [["business_partner.jsonl"]]


def test_each_tenant_registers_its_own_engine_tenant_on_its_own_folder(monkeypatch):
    monkeypatch.delenv("ALETHEIA_TENANT", raising=False)
    monkeypatch.delenv("ALETHEIA_RECORDS_ENGINE_DIR", raising=False)
    posted = []
    monkeypatch.setattr(engine, "_call", lambda path, body=None, **k: posted.append((path, body)) or {})
    assert records.register_engine_tenant("ta") and records.register_engine_tenant("tb")
    assert records.register_engine_tenant(DEFAULT_TID)
    assert posted == [("/api/tenants", {"id": "meridian-ta", "name": "Meridian", "data_dir": "/data/records/ta"}),
                      ("/api/tenants", {"id": "meridian-tb", "name": "Meridian", "data_dir": "/data/records/tb"}),
                      # the deployment's own tenant keeps the engine tenant every tenant shared before 0.0.858
                      ("/api/tenants", {"id": "meridian", "name": "Meridian",
                                        "data_dir": f"/data/records/{DEFAULT_TID}"})]


def test_every_fact_graph_route_asks_the_engine_for_the_callers_tenant_only(monkeypatch):
    seen = []

    def fake(name):
        return lambda tid, *a: seen.append((name, tid)) or {"available": True, "result": {}}

    for name in ("standing", "foresight", "to_learn", "memory_search", "chat", "teach"):
        monkeypatch.setattr(engine, name, fake(name))
    tid = str(TENANT.id)
    run(routes.fact_graph_standing(req(None), tenant=TENANT))
    run(routes.fact_graph_foresight(req(None), days=7, tenant=TENANT))
    run(routes.fact_graph_learn(req(None), tenant=TENANT))
    run(routes.fact_graph_search(req(None), q="x", module=None, tenant=TENANT))
    run(routes.fact_graph_chat(req(None), q="x", module=None, tenant=TENANT))
    run(routes.fact_graph_teach(routes.TeachBody(term="a", attribute="b"), tenant=TENANT))
    assert seen == [(n, tid) for n in ("standing", "foresight", "to_learn", "memory_search", "chat", "teach")]


def test_ask_meridians_fact_graph_asks_for_the_sessions_tenant(monkeypatch):
    seen = []
    monkeypatch.setattr(engine, "chat", lambda tid, q: seen.append((tid, q)) or {"available": False})
    src = a.DbSources(None, TENANT, None)
    assert run(src.fact_graph("who")) is None and seen == [(str(TENANT.id), "who")]


def test_two_workers_migrating_at_once_neither_raises_nor_touches_another_tenant(rec_dir, monkeypatch):
    mm = _legacy(rec_dir, DEFAULT_TID, "material_master")
    bp = _legacy(rec_dir, DEFAULT_TID, "business_partner")
    other = _legacy(rec_dir, "tb", "hcm")
    listing = records._legacy_files(DEFAULT_TID)  # worker A lists ...
    assert records.migrate_legacy(DEFAULT_TID) == 2  # ... worker B moves both files ...
    monkeypatch.setattr(records, "_legacy_files", lambda t: listing)
    assert records.migrate_legacy(DEFAULT_TID) == 0  # ... and A, working from its stale listing, skips them
    assert not mm.exists() and not bp.exists() and other.exists()
    assert sorted(p.name for p in (rec_dir / DEFAULT_TID).glob("*.jsonl")) == ["business_partner.jsonl",
                                                                               "material_master.jsonl"]
    assert json.loads(other.read_text().splitlines()[0])["tenant_id"] == "tb"


def test_a_file_that_vanishes_between_check_and_move_is_skipped(rec_dir, monkeypatch):
    path = _legacy(rec_dir, DEFAULT_TID, "material_master")
    real = records.os.replace

    def gone(src, dst):  # another worker moved it after this one read its manifest
        if src == str(path):
            raise FileNotFoundError(src)
        return real(src, dst)

    monkeypatch.setattr(records.os, "replace", gone)
    assert records.migrate_legacy(DEFAULT_TID) == 0
    (rec_dir / DEFAULT_TID).mkdir(exist_ok=True)
    (rec_dir / DEFAULT_TID / "material_master.jsonl").write_text("newer\n")
    real_remove = records.os.remove
    monkeypatch.setattr(records.os, "remove", lambda p: (_ for _ in ()).throw(FileNotFoundError(p))
                        if p == str(path) else real_remove(p))
    assert records.migrate_legacy(DEFAULT_TID) == 0


# ── the worker task: register when files moved, warn when registration fails, never crash ──

class _Conn:
    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False

    def execute(self, *a, **k):
        return SimpleNamespace(scalar=lambda: None)


def _task(monkeypatch, register):
    from workers.tasks import aletheia_records as task

    monkeypatch.setattr(task, "get_sync_engine", lambda: SimpleNamespace(connect=_Conn))
    monkeypatch.setattr(records, "register_engine_tenant", register)
    return task


def test_the_task_registers_when_files_moved_even_with_nothing_sent(rec_dir, monkeypatch):
    _legacy(rec_dir, DEFAULT_TID, "material_master")
    calls = []
    task = _task(monkeypatch, lambda t: calls.append(t) or True)
    out = task.send_records.run("v1", DEFAULT_TID, [], "unused.parquet")
    assert out["moved"] == 1 and calls == [DEFAULT_TID]


@pytest.mark.parametrize("outcome", ["refused", "raises"])
def test_a_failed_registration_warns_and_does_not_crash_the_task(rec_dir, monkeypatch, caplog, outcome):
    import logging

    _legacy(rec_dir, DEFAULT_TID, "material_master")

    def register(t):
        if outcome == "raises":
            raise RuntimeError("engine down")
        return False

    task = _task(monkeypatch, register)
    with caplog.at_level(logging.INFO, logger="meridian.workers.aletheia_records"):
        out = task.send_records.run("v1", DEFAULT_TID, [], "unused.parquet")
    assert out["status"] == "done"
    assert any(r.levelno == logging.WARNING and "not" in r.getMessage() for r in caplog.records)
    assert not any(r.levelno == logging.INFO for r in caplog.records)


def test_nothing_moved_and_nothing_sent_does_not_register(rec_dir, monkeypatch):
    calls = []
    task = _task(monkeypatch, lambda t: calls.append(t) or True)
    assert task.send_records.run("v1", DEFAULT_TID, [], "unused.parquet")["moved"] == 0 and calls == []
