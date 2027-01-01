"""Slice L5, safe OData load: whole people per call, an explicit purgeType on every call, per-record isolation,
idempotent retries and a dry run that checks. The SF target is a mocked HTTP transport; names are synthetic."""

import json
from types import SimpleNamespace

import httpx

import sap.successfactors as sf
from api.services.migration import instance_move as im
from sap.base import CloudConnectionParams
from sap.successfactors import SuccessFactorsConnector

BASE = "https://sf.example.test"


def _target(fail_user=None):
    """A real SuccessFactorsConnector on a mocked transport. Every POST body is kept; a call carrying
    ``fail_user`` answers 500 every time, so its retries run out."""
    posts: list[dict] = []

    def handler(req):
        if req.method == "GET":
            return httpx.Response(200, json={"d": {"results": []}})
        body = json.loads(req.content)
        posts.append({"params": dict(req.url.params), "ids": [(r["userId"], r["startDate"]) for r in body]})
        if fail_user is not None and any(r["userId"] == fail_user for r in body):
            return httpx.Response(500, text="server error")
        return httpx.Response(200, json={"d": [{"key": None, "status": "OK", "httpCode": 200} for _ in body]})
    c = SuccessFactorsConnector()
    c._params = CloudConnectionParams(base_url=BASE, company_id="toyco", auth_type="basic", password="not-real")
    c._client = httpx.Client(base_url=BASE, transport=httpx.MockTransport(handler))
    c.ping = lambda: True
    return c, posts


def _history(people: dict[str, int]) -> list[tuple[str, dict]]:
    """Effective-dated records, oldest first per person: {user: number of time slices}."""
    return [(f"USERID={u}|START_DATE={d}", {"userId": u, "startDate": f"/Date({d})/"})
            for u, n in people.items() for d in range(n)]


def _step(recs, purge="incremental", **kw):
    s = {"entity": "ToyJob", "wave": 7, "method": "upsert", "pass": 1, "purge_type": purge, **kw}
    s["batches"] = im.person_batches(s, recs)
    return s


def _calls_per_person(posts) -> dict[str, int]:
    seen: dict[str, set[int]] = {}
    for i, p in enumerate(posts):
        for u, _ in p["ids"]:
            seen.setdefault(u, set()).add(i)
    return {u: len(c) for u, c in seen.items()}


def test_a_person_with_250_rows_goes_in_one_call(monkeypatch):
    """Gap 2: 200 people per batch were cut into 200-record calls, so one person's history straddled two calls and
    the second call's full purge deleted what the first wrote."""
    monkeypatch.setattr(sf.time, "sleep", lambda s: None)
    c, posts = _target()
    recs = _history({"p0": 3, "big": 250, **{f"p{i}": 2 for i in range(1, 400)}})
    rep = im.load([_step(recs, "full")], c, im.MemoryStore(), dry_run=False)
    assert rep["status"] == "completed"
    assert set(_calls_per_person(posts).values()) == {1}  # no person spans two calls
    big = next(p for p in posts if ("big", "/Date(0)/") in p["ids"])
    assert sum(u == "big" for u, _ in big["ids"]) == 250
    assert all(len(p["ids"]) <= 1000 for p in posts) and sum(len(p["ids"]) for p in posts) == len(recs)


def test_person_batches_cap_people_and_records_at_a_person_boundary():
    recs = _history({f"p{i}": 3 for i in range(10)})
    assert [len(b) for b in im.person_batches({}, recs, size=4)] == [12, 12, 6]
    assert [len(b) for b in im.person_batches({}, recs, size=100, max_records=10)] == [9, 9, 9, 3]


def test_full_purge_is_never_split_a_history_over_the_limit_goes_full_then_incremental(monkeypatch):
    """SAP allows 1,000 records per upsert (API guide p.263-264). A longer history cannot be one call: the first
    call purges in full, the rest are incremental, which adds slices without deleting (p.161)."""
    monkeypatch.setattr(sf.time, "sleep", lambda s: None)
    c, posts = _target()
    step = _step(_history({"a": 2, "long": 1200, "b": 2}), "full")
    assert [len(b) for b in step["batches"]] == [2, 1000, 200, 2]
    assert im.batch_purges(step, step["batches"]) == ["full", "full", "incremental", "full"]
    rep = im.load([step], c, im.MemoryStore(), dry_run=False, workers=1)
    assert [p["params"]["purgeType"] for p in posts] == ["full", "full", "incremental", "full"]
    assert posts[1]["ids"][0] == ("long", "/Date(0)/") and posts[2]["ids"][-1] == ("long", "/Date(1199)/")
    assert rep["waves"][0]["steps"][0]["calls"] == {
        "purgeType=full&strictTransactionIsolate=false": 3, "purgeType=incremental&strictTransactionIsolate=true": 1}


def test_every_call_sends_a_purge_type_and_isolates_records_unless_it_purges_in_full(monkeypatch):
    monkeypatch.setattr(sf.time, "sleep", lambda s: None)
    c, posts = _target()
    raw = {"entity": "ToyRaw", "wave": 9, "method": "upsert", "pass": 1, "raw": True,
           "purge_type": im.PURGE_DEFAULT}
    raw["batches"] = im.person_batches(raw, _history({"r": 2}))
    steps = [_step(_history({"a": 2})), {**_step(_history({"b": 2}), "full"), "entity": "ToyJob2"}, raw]
    im.load(steps, c, im.MemoryStore(), dry_run=False)
    assert [(p["params"]["purgeType"], p["params"]["strictTransactionIsolate"]) for p in posts] == [
        ("incremental", "true"), ("full", "false"), ("incremental", "true")]


def test_a_mid_run_500_then_retry_resends_the_failed_people_once(monkeypatch):
    monkeypatch.setattr(sf.time, "sleep", lambda s: None)
    c, posts = _target(fail_user="p2")
    step = _step(_history({f"p{i}": 2 for i in range(6)}), "full")
    step["batches"] = im.person_batches(step, _history({f"p{i}": 2 for i in range(6)}), size=2)
    store = im.MemoryStore()
    im.load([step], c, store, dry_run=False, workers=1)
    failed = {(r["entity"], r["key"]) for r in store.rows if r["status"] == "failed"}
    assert {k.split("|")[0] for _, k in failed} == {"USERID=p2", "USERID=p3"}
    ok_before = {r["key"] for r in store.rows if r["status"] == "ok"}
    c2, posts2 = _target()
    # a retry of one slice of a full-purge person resends the whole person (one slice alone would purge the other)
    retry = im.MemoryStore()
    im.load([step], c2, retry, dry_run=False, only={next(iter(failed))})
    resent = [i for p in posts2 for i in p["ids"]]
    assert len(posts2) == 1 and {u for u, _ in resent} <= {"p2", "p3"} and len(resent) == 2 * len({u for u, _ in resent})
    assert not ok_before & {r["key"] for r in retry.rows}  # nothing that loaded is sent twice


def test_resume_after_a_stop_skips_what_was_sent(monkeypatch):
    monkeypatch.setattr(sf.time, "sleep", lambda s: None)
    step = _step(_history({f"p{i}": 1 for i in range(4)}))
    step["batches"] = im.person_batches(step, _history({f"p{i}": 1 for i in range(4)}), size=1)
    store = im.MemoryStore()
    c, posts = _target()
    orig = store.record

    def record_then_stop(*a):
        orig(*a)
        store.stop = len(store.rows) >= 2
    store.record = record_then_stop
    assert im.load([step], c, store, dry_run=False, workers=1)["status"] == "stopped"
    store.stop, store.record = False, orig
    c2, posts2 = _target()
    im.load([step], c2, store, dry_run=False, workers=1)
    assert [p["ids"] for p in posts + posts2] == [[(f"p{i}", "/Date(0)/")] for i in range(4)]


def test_delta_under_full_purge_keeps_whole_people():
    step = _step(_history({"a": 3, "b": 2}), "full")
    out = [b for b in im.whole_people(step, step["batches"], {"USERID=a|START_DATE=2"}) if b]
    assert [k for b in out for k, _ in b] == ["USERID=a|START_DATE=0", "USERID=a|START_DATE=1", "USERID=a|START_DATE=2"]
    inc = _step(_history({"a": 3, "b": 2}))
    assert [k for b in im.whole_people(inc, inc["batches"], {"USERID=a|START_DATE=2"}) for k, _ in b] == [
        "USERID=a|START_DATE=2"]


def _rule(check_id, field, keys, grain="TOYJOB"):
    return SimpleNamespace(check_id=check_id, field=field, passed=False, error=None, failing_record_keys=keys,
                           grain=grain)


def test_dry_run_runs_the_rules_the_metadata_and_reports_per_record():
    recs = [("USERID=a|START_DATE=0", {"userId": "a", "startDate": "/Date(0)/", "note": "x"}),
            ("USERID=b|START_DATE=0", {"userId": "b", "startDate": "/Date(0)/", "ghost": "y"}),
            ("USERID=c|START_DATE=0", {"startDate": "/Date(0)/"})]
    step = _step(recs, table="TOYJOB")
    meta = {"ToyJob": {"upsertable": True, "creatable": True, "updatable": True,
                       "properties": {"userId": {"required": True}, "startDate": {"required": True},
                                      "note": {"required": False}}}}
    rules = [_rule("R1", "note", ["USERID=a|START_DATE=0"]),
             SimpleNamespace(check_id="R2", field="x", passed=True, error=None, failing_record_keys=[], grain=None)]
    c = SimpleNamespace(upsert=lambda *a, **k: (_ for _ in ()).throw(AssertionError("a dry run sent a record")))
    summary = im.dry_run_findings([step], None, meta, None, rules)
    assert summary["checks_run"][0] == "rules (2 results)" and any(x.startswith("reference checks") for x in summary["not_run"])
    store = im.MemoryStore()
    rep = im.load([step], c, store)
    by = {r["key"].split("|")[0]: r for r in store.rows}
    assert by["USERID=a"]["status"] == "checked" and "rule R1 fails on note" in by["USERID=a"]["message"]
    assert by["USERID=b"]["status"] == "failed" and "ToyJob.ghost is not in the target's $metadata" in by["USERID=b"]["message"]
    assert by["USERID=c"]["status"] == "failed" and "required field userId" in by["USERID=c"]["message"]
    assert "validated" not in {r["status"] for r in store.rows}
    srep = rep["waves"][0]["steps"][0]
    assert (srep["ok"], srep["failed"], rep["status"]) == (1, 2, "completed")  # a dry run reports every record


def test_dry_run_without_the_target_catalogue_says_so():
    step = _step(_history({"a": 1}), table="TOYJOB")
    summary = im.dry_run_findings([step], None, None, None, [], "target not reachable")
    assert summary["checks_run"] == [] and "target $metadata checks: target not reachable" in summary["not_run"]
    store = im.MemoryStore()
    im.load([step], None, store)
    assert [r["status"] for r in store.rows] == ["checked"]


def test_dry_run_checks_every_record_not_the_first_hundred():
    recs = [(f"USERID=u{i}|START_DATE=0", {"startDate": "/Date(0)/"}) for i in range(250)]
    step = _step(recs, table="TOYJOB")
    meta = {"ToyJob": {"upsertable": True, "creatable": True, "updatable": True,
                       "properties": {"userId": {"required": True}, "startDate": {"required": True}}}}
    im.dry_run_findings([step], None, meta)
    store = im.MemoryStore()
    im.load([step], None, store)
    assert sum(r["status"] == "failed" for r in store.rows) == 250
