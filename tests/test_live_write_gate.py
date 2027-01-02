"""The live-write gate's checks (api/services/live_write_gate.py), one refusal at a time, without a database or SAP.
The advisory lock against a real Postgres is in tests/test_live_write_gate_pg.py; the proof that every SAP write goes
through the gate is tests/test_live_write_gate_coverage.py."""
from __future__ import annotations

import contextlib
import datetime as dt

import pytest

from api.config import settings
from api.services import live_write_gate as gate

SRC = {"id": "00000000-0000-0000-0000-00000000000a", "host": "src", "client": "100", "sysnr": "00"}
TGT = {"id": "00000000-0000-0000-0000-00000000000b", "system_type": "s4hana_cloud", "environment": "QAS",
       "base_url": "https://t.example/", "company_id": "", "host": None, "client": None, "sysnr": None,
       "saprouter": None, "token_url": "https://t.example/oauth/token", "auth_type": "oauth2", "username": "LOADER",
       "migration_target": True, "write_credential": True, "write_username": "WRITER", "write_staging_user": None}


def _approval(target=TGT, by="approver", sha="abc", decision="approved", **kw):
    return gate.Approval(decision, by, sha, {target["id"]: gate.fingerprint(target)}, **kw)


@pytest.mark.parametrize("env", ["PRD", "prd", "PROD", "prod", "Production", " production ", "LIVE", "Productive"])
def test_every_spelling_of_production_is_production(env):
    assert gate.is_production(env)


@pytest.mark.parametrize("env", ["QAS", "DEV", "dev", "", None, "preprod", "PRD-COPY"])
def test_other_environments_are_not_production(env):
    assert not gate.is_production(env)


def test_environment_is_normalised_or_refused():
    assert gate.normalise_environment(" prd ") == "PRD" and gate.normalise_environment(None) is None
    for bad in ("PROD", "Production", "live", ""):
        with pytest.raises(ValueError):
            gate.normalise_environment(bad)


def test_the_systems_api_refuses_a_production_label_it_does_not_know():
    from pydantic import ValidationError

    from api.routes.systems import RegisterSystemRequest, UpdateSystemRequest
    assert RegisterSystemRequest(name="x", environment="prd").environment == "PRD"
    assert UpdateSystemRequest(environment="qas").environment == "QAS"
    for model in (lambda v: RegisterSystemRequest(name="x", environment=v), lambda v: UpdateSystemRequest(environment=v)):
        for v in ("PROD", "prod", "Production"):
            with pytest.raises(ValidationError):
                model(v)


def test_the_fingerprint_ignores_case_and_a_trailing_slash_and_nothing_else():
    same = {**TGT, "base_url": "HTTPS://T.EXAMPLE", "environment": "qas"}
    assert gate.fingerprint(same) == gate.fingerprint(TGT)
    for k, v in (("base_url", "https://other.example"), ("environment", "PRD"), ("host", "h2"), ("client", "200"),
                 ("production_writes_allowed", True),
                 ("company_id", "C2"), ("username", "OTHER"), ("id", "00000000-0000-0000-0000-00000000000c"),
                 ("token_url", "https://t.example/other"), ("saprouter", "/H/r/S/3299/H/")):
        assert gate.fingerprint({**TGT, k: v}) != gate.fingerprint(TGT), k
    # every label that reads as production is one fingerprint: relabelling PRD as PROD changes nothing
    assert gate.fingerprint({**TGT, "environment": "PROD"}) == gate.fingerprint({**TGT, "environment": "PRD"})


def test_four_eyes_binds_the_approver_the_content_and_the_target():
    ok = dict(starter="starter", content_sha256="abc", target=TGT)
    assert gate.approval_refusal(_approval(), **ok) is None
    assert gate.approval_refusal(None, **ok)[0] == 409
    assert gate.approval_refusal(_approval(decision="rejected"), **ok)[0] == 409
    assert gate.approval_refusal(_approval(by="starter"), **ok)[0] == 403
    assert gate.approval_refusal(_approval(), **{**ok, "starter": None})[0] == 403
    assert gate.approval_refusal(_approval(sha="other"), **ok) == (409, gate.CONTENT_CHANGED)
    assert gate.approval_refusal(_approval(), **{**ok, "content_sha256": None}) == (409, gate.CONTENT_CHANGED)
    assert gate.approval_refusal(gate.Approval("approved", "approver", "abc", None), **ok) == (409, gate.NOT_BOUND)
    moved = {**TGT, "base_url": "https://attacker.example"}
    assert gate.approval_refusal(_approval(), **{**ok, "target": moved}) == (409, gate.TARGET_CHANGED)
    relabelled = {**TGT, "environment": "DEV"}
    assert gate.approval_refusal(_approval(), **{**ok, "target": relabelled}) == (409, gate.TARGET_CHANGED)
    old = dt.datetime(2026, 1, 1, tzinfo=dt.timezone.utc)
    stale = _approval(decided_at=old, content_at=old + dt.timedelta(minutes=1))
    assert gate.approval_refusal(stale, **ok) == (409, gate.CONTENT_CHANGED)
    # a kind that binds no content (the run's cleaned tables) still binds the approver and the target
    assert gate.approval_refusal(_approval(sha=None), **{**ok, "content_sha256": None}, binds_content=False) is None


@pytest.fixture
def world(monkeypatch):
    """The gate on fakes: live write-back on, no sandbox, the target row as the test sets it."""
    state = {"target": dict(TGT), "sandbox": False, "locked": set(), "connected": [], "closed": [], "params": []}
    monkeypatch.setattr(settings, "live_writeback_enabled", True)
    monkeypatch.setattr("api.services.sandbox.held_back_sync", lambda *a, **k: state["sandbox"])
    monkeypatch.setattr(gate, "target_row", lambda s, t, sid: state["target"])

    @contextlib.contextmanager
    def lock(session, key, what="run"):
        if key in state["locked"]:
            raise gate.LiveWriteRefused(409, gate.BUSY.format(what=what), "busy")
        state["locked"].add(key)
        try:
            yield
        finally:
            state["locked"].discard(key)
    monkeypatch.setattr(gate, "run_lock", lock)

    def write_params(session, tenant_id, system_id, credential="sap"):
        state["params"].append(credential)
        return {"system_type": "s4hana_cloud", "user": "WRITER", "username": "WRITER", "client_id": "write-client",
                "credential": credential}
    monkeypatch.setattr("api.services.write_credential.write_params", write_params)
    return state


class _Session:
    def commit(self):
        pass


class _Conn:
    def __init__(self, state, ok=True):
        self.state, self.ok = state, ok

    def ping(self):
        return self.ok

    def close(self):
        self.state["closed"].append(self)


def _open(state, kind="s4_load", approval=None, ok=True, **kw):
    args = dict(target_id=TGT["id"], subject="run-1", source=SRC, approval=approval or _approval(),
                starter="starter", content_sha256="abc",
                connect=lambda p: state["connected"].append(p) or _Conn(state, ok))
    return gate.opened(_Session(), kind, "tenant", **{**args, **kw})


def _refused(state, **kw):
    before = len(state["connected"])
    with pytest.raises(gate.LiveWriteRefused) as e:
        with _open(state, **kw):
            pytest.fail("the block ran")
    assert len(state["connected"]) == before  # refused before any connection
    return e.value


def test_a_clean_write_opens_pings_and_closes(world):
    with _open(world) as conn:
        assert conn.ping()
    assert len(world["connected"]) == 1 and len(world["closed"]) == 1 and not world["locked"]
    # the connection is built from the write credential, never the extraction user
    assert world["connected"][0]["user"] == "WRITER" and world["params"] == ["sap"]


def test_every_kind_is_refused_without_a_write_credential(world):
    from api.services import write_credential as wc

    world["target"] = {**TGT, "write_credential": False, "write_username": None}
    for kind in gate.POLICIES:
        approval = _approval(target=world["target"])
        e = _refused(world, kind=kind, approval=approval)
        assert (e.status, e.code, e.detail) == (409, "credential", wc.NO_WRITE_CREDENTIAL), kind
    assert world["params"] == []  # the credential is never opened for a refused write


def test_sql_into_the_staging_schema_needs_the_staging_write_user(world):
    from api.services import write_credential as wc

    for kind in ("staging_testrun", "staging_load"):
        e = _refused(world, kind=kind, credential="staging", approval=_approval())
        assert (e.code, e.detail) == ("credential", wc.NO_STAGING_WRITE)
    world["target"] = {**TGT, "write_staging_user": "STG_WRITER"}
    with _open(world, kind="staging_load", credential="staging", approval=_approval(target=world["target"])):
        pass
    assert world["params"] == ["staging"] and world["connected"][-1]["credential"] == "staging"


def test_the_fingerprint_binds_the_write_user_name_only_when_one_is_set():
    without = {k: v for k, v in TGT.items() if not k.startswith("write_")}
    assert gate.fingerprint({**without, "write_credential": False, "write_username": None}) == gate.fingerprint(without)
    assert gate.fingerprint(TGT) != gate.fingerprint(without)
    assert gate.fingerprint({**TGT, "write_username": "OTHER"}) != gate.fingerprint(TGT)
    assert gate.fingerprint({**TGT, "write_staging_user": "STG"}) != gate.fingerprint(TGT)


def test_the_switch_is_read_at_send_time(world, monkeypatch):
    monkeypatch.setattr(settings, "live_writeback_enabled", False)
    e = _refused(world)
    assert (e.status, e.code, e.detail) == (403, "off", gate.LIVE_OFF)
    e = _refused(world, kind="bapi_fix")
    assert (e.status, e.detail) == (409, gate.WRITEBACK_OFF)


def test_the_sandbox_holds_every_kind(world):
    world["sandbox"] = True
    for kind in gate.POLICIES:
        assert _refused(world, kind=kind).code == "sandbox"


@pytest.mark.parametrize("env", ["PRD", "prod", "Production"])
def test_a_migration_load_never_reaches_production(world, env):
    world["target"] = {**TGT, "environment": env}
    for kind in ("staging_testrun", "staging_load", "staging_workbook", "s4_load", "cloud_load", "fieldglass_upload"):
        approval = _approval(target=world["target"])
        e = _refused(world, kind=kind, approval=approval)
        assert (e.status, e.code, e.detail) == (409, "target", gate.PRODUCTION)


WRITE_BACKS_AND_MOVES = ("bapi_fix", "batch_writeback", "golden_record", "change_request", "instance_move")


@pytest.mark.parametrize("env", ["PRD", "prod", "Production"])
def test_write_backs_and_moves_never_reach_a_production_system_no_admin_opened(world, env):
    world["target"] = {**TGT, "environment": env}
    for kind in WRITE_BACKS_AND_MOVES:
        e = _refused(world, kind=kind, approval=_approval(target=world["target"]))
        assert (e.status, e.code, e.detail) == (409, "target", gate.PRODUCTION_NOT_OPENED)


def test_write_backs_and_moves_reach_a_production_system_an_admin_opened(world):
    world["target"] = {**TGT, "environment": "PRD", "production_writes_allowed": True}
    for kind in WRITE_BACKS_AND_MOVES:
        with _open(world, kind=kind, approval=_approval(target=world["target"])):
            pass
    # a migration load stays refused on an opened production system
    e = _refused(world, kind="s4_load", approval=_approval(target=world["target"]))
    assert e.detail == gate.PRODUCTION


def test_opening_or_closing_production_writes_voids_earlier_approvals(world):
    closed = {**TGT, "environment": "PRD"}
    world["target"] = {**closed, "production_writes_allowed": True}
    e = _refused(world, kind="bapi_fix", approval=_approval(target=closed))  # approved while it was closed
    assert e.detail == gate.TARGET_CHANGED


def test_the_move_checks_its_source_and_target_and_the_write_backs_do_not():
    assert gate.POLICIES["instance_move"].migration_load and not gate.POLICIES["instance_move"].refuse_production
    for kind in ("bapi_fix", "batch_writeback", "golden_record", "change_request"):
        assert not gate.POLICIES[kind].migration_load  # the system of record is the source by design


def test_a_migration_load_needs_a_flagged_target_other_than_the_source(world):
    world["target"] = {**TGT, "migration_target": False}
    assert "migration target" in _refused(world, approval=_approval(target=world["target"])).detail
    world["target"] = {**TGT, "id": SRC["id"]}
    assert "same system" in _refused(world, approval=_approval(target=world["target"])).detail


def test_an_unregistered_target_is_refused(world):
    world["target"] = None
    assert _refused(world).code == "target"


def test_a_target_edited_after_the_approval_voids_it(world):
    approval = _approval()
    world["target"] = {**TGT, "base_url": "https://elsewhere.example"}
    e = _refused(world, approval=approval)
    assert (e.status, e.code, e.detail) == (409, "approval", gate.TARGET_CHANGED)


def test_the_approver_must_differ_and_the_content_must_match(world):
    assert _refused(world, approval=_approval(by="starter")).status == 403
    assert _refused(world, content_sha256="changed").detail == gate.CONTENT_CHANGED
    assert _refused(world, approval=gate.Approval("approved", "approver", "abc", None)).detail == gate.NOT_BOUND


def test_a_test_run_needs_no_approval_but_every_other_check(world):
    with _open(world, kind="staging_testrun", approval=None, starter=None, content_sha256=None):
        pass
    world["target"] = {**TGT, "environment": "PRD"}
    assert _refused(world, kind="staging_testrun", approval=None).code == "target"


def test_two_sends_of_one_subject_never_run_at_once(world):
    with _open(world):
        e = _refused(world)
        assert (e.status, e.code) == (409, "busy")
    with _open(world):  # released after the first
        pass


def test_a_refused_ping_sends_nothing_and_closes(world):
    with pytest.raises(gate.LiveWriteRefused) as e:
        with _open(world, ok=False):
            pytest.fail("the block ran")
    assert (e.value.status, e.value.code, e.value.detail) == (502, "preflight", gate.UNREACHABLE)
    assert len(world["closed"]) == 1 and not world["locked"]


def test_every_kind_has_a_policy_and_write_backs_answer_in_their_own_words():
    for kind, p in gate.POLICIES.items():
        assert p.four_eyes or kind == "staging_testrun"
        assert p.binds_content or kind in ("staging_testrun", "staging_load")


def test_the_route_answer_of_a_refusal_is_an_http_error():
    from fastapi.testclient import TestClient

    from api.main import app

    @app.get("/__gate_probe")
    def probe():  # noqa: ANN202
        raise gate.LiveWriteRefused(409, "refused here", "target")
    try:
        r = TestClient(app).get("/__gate_probe")
    finally:
        app.router.routes.pop()
    assert r.status_code == 409 and r.json() == {"detail": "refused here"}


def test_services_raise_the_domain_error_never_http():
    import ast
    import inspect
    names = {n.id if isinstance(n, ast.Name) else n.attr for n in ast.walk(ast.parse(inspect.getsource(gate)))
             if isinstance(n, (ast.Name, ast.Attribute))}
    assert "HTTPException" not in names and "fastapi" not in inspect.getsource(gate).split('"""', 2)[2]
