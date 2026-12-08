"""Academy rules that need no database: serial, cooldown, draw, scoring, key stripping, task checks, sync validation,
permissions and route gating."""
import json
import random
import uuid
from datetime import datetime, timedelta, timezone

import pytest

from api.services import academy as ac
from api.services import academy_sync as sy
from api.services.rbac import has_permission


def _q(i, module, kind="single", answer=("a",)):
    return {"key": f"q{i}", "module_key": module, "kind": kind, "prompt": f"P{i}", "explanation": "because",
            "options": [{"id": x, "text": x.upper()} for x in "abcd"], "answer": list(answer)}


def test_serial_format_and_entropy():
    s = {ac.new_serial() for _ in range(200)}
    assert len(s) == 200
    assert all(ac.SERIAL_RE.match(x) for x in s)
    assert ac.new_serial(2031).startswith("MA-2031-")
    assert not any(c in x[8:] for x in s for c in "ILOU")


def test_cooldown_1h_1h_24h():
    assert [ac.cooldown_for(n) for n in (1, 2, 3, 4)] == [timedelta(hours=1)] * 2 + [timedelta(hours=24)] * 2


def test_add_months_24_and_month_end():
    assert ac.add_months(datetime(2026, 12, 8, tzinfo=timezone.utc), 24).date().isoformat() == "2028-12-08"
    assert ac.add_months(datetime(2026, 2, 28, tzinfo=timezone.utc), 12).date().isoformat() == "2027-02-28"
    assert ac.add_months(datetime(2028, 2, 29, tzinfo=timezone.utc), 12).date().isoformat() == "2029-02-28"


def test_video_done_threshold():
    assert ac.video_is_done(90, 100) and not ac.video_is_done(89, 100) and not ac.video_is_done(5, 0)


def test_draw_fifteen_one_per_module_no_repeats():
    mods = [f"m{i}" for i in range(5)]
    pool = [_q(i, mods[i % 5]) for i in range(40)]
    for seed in range(25):
        d = ac.draw_questions(pool, mods, 15, rng=random.Random(seed))
        keys = [q["key"] for q in d]
        assert len(d) == 15 and len(set(keys)) == 15
        assert {q["module_key"] for q in d} == set(mods)


def test_draw_prefers_questions_not_in_previous_attempt():
    pool = [_q(i, "m0") for i in range(30)]
    prev = {f"q{i}" for i in range(15)}
    d = ac.draw_questions(pool, ["m0"], 15, previous=prev, rng=random.Random(1))
    assert not prev & {q["key"] for q in d}


def test_draw_small_pool_returns_all():
    pool = [_q(i, "m0") for i in range(4)]
    assert len(ac.draw_questions(pool, ["m0"], 10)) == 4


def test_public_question_never_leaks_the_key():
    q = _q(1, "m0")
    pub = ac.public_question(q, ["d", "c", "b", "a"])
    blob = json.dumps(pub)
    assert "answer" not in blob and "explanation" not in blob and "because" not in blob
    assert [o["id"] for o in pub["options"]] == ["d", "c", "b", "a"]


def test_attempt_payload_has_no_answer_key():
    qs = [_q(1, "m0"), _q(2, "m0")]
    att = {"id": uuid.uuid4(), "kind": "exam", "attempt_no": 1, "started_at": ac.now(), "expires_at": ac.now(),
           "answers": {}, "question_ids": ["q1", "q2"], "option_order": {"q1": ["b", "a", "c", "d"]}}
    out = json.dumps(ac.attempt_payload(att, qs, 80), default=str)
    assert '"answer"' not in out and "explanation" not in out


@pytest.mark.parametrize("kind,answer,given,ok", [
    ("single", ["a"], "a", True), ("single", ["a"], "b", False), ("single", ["a"], None, False),
    ("multi", ["a", "c"], ["c", "a"], True), ("multi", ["a", "c"], ["a"], False), ("multi", ["a", "c"], ["a", "c", "d"], False),
    ("order", ["a", "b", "c"], ["a", "b", "c"], True), ("order", ["a", "b", "c"], ["b", "a", "c"], False),
])
def test_is_correct(kind, answer, given, ok):
    assert ac.is_correct(_q(1, "m", kind, answer), given) is ok


def _exam(n_right, n=15):
    qs = [_q(i, "m0") for i in range(n)]
    return qs, {f"q{i}": ("a" if i < n_right else "b") for i in range(n)}


def test_pass_at_12_of_15_fail_at_11():
    qs, ans = _exam(12)
    assert ac.score_attempt(qs, ans, 80)["passed"] is True
    qs, ans = _exam(11)
    s = ac.score_attempt(qs, ans, 80)
    assert s["passed"] is False and s["score_pct"] == 73


def test_ten_question_exam_needs_eight():
    qs, ans = _exam(8, 10)
    assert ac.score_attempt(qs, ans, 80)["passed"]
    qs, ans = _exam(7, 10)
    assert not ac.score_attempt(qs, ans, 80)["passed"]


def test_review_hides_answers_on_fail_and_shows_on_pass():
    qs, ans = _exam(11)
    s = ac.score_attempt(qs, ans, 80)
    rev = ac.build_review(qs, ans, s["results"], False)
    assert len(rev) == 4 and all("correct_answer" not in r and "explanation" not in r for r in rev)
    qs, ans = _exam(14)
    s = ac.score_attempt(qs, ans, 80)
    rev = ac.build_review(qs, ans, s["results"], True)
    assert len(rev) == 15 and all("correct_answer" in r for r in rev)


def test_module_check_needs_all_correct():
    qs = [_q(i, "m0") for i in range(3)]
    assert ac.score_attempt(qs, {"q0": "a", "q1": "a", "q2": "a"}, ac.CHECK_PASS_MARK)["passed"]
    assert not ac.score_attempt(qs, {"q0": "a", "q1": "a", "q2": "b"}, ac.CHECK_PASS_MARK)["passed"]


def test_check_task_kinds():
    route = {"kind": "route", "match": {"path": r"^/runs/\d+$", "query": {"tab": "issues"}}}
    assert ac.check_task(route, {"path": "/runs/7", "query": {"tab": "issues"}}) == (True, None)
    assert ac.check_task(route, {"path": "/home"}) == (False, "path_mismatch")
    assert ac.check_task(route, {"path": "/runs/7", "query": {"tab": "x"}}) == (False, "query_mismatch")
    assert ac.check_task({"kind": "audit"}, {}, audit_seen=True)[0]
    assert ac.check_task({"kind": "audit"}, {}) == (False, "action_not_seen")
    assert ac.check_task({"kind": "attest"}, {"attested": True})[0]
    assert not ac.check_task({"kind": "attest"}, {"attested": "yes"})[0]


def test_matrix_status_first_match_wins():
    t = datetime(2026, 12, 8, tzinfo=timezone.utc)
    past, future = t - timedelta(days=1), t + timedelta(days=1)
    f = lambda s, due, req=True: ac.matrix_status(status=s, required=req, due_at=due, at=t)  # noqa: E731
    assert f("passed", past) == "passed"
    assert f("failed", past) == "overdue"
    assert f("failed", future) == "failed"
    assert f("in_progress", future) == "in_progress"
    assert f("not_started", past, req=False) == "not_started"


def test_canonical_hash_is_key_order_independent():
    assert ac.canonical_sha256({"a": 1, "b": 2}) == ac.canonical_sha256({"b": 2, "a": 1})


def test_academy_error_detail_is_json_safe():
    e = ac.AcademyError(409, "locked", retry_at=ac.now())
    assert e.status == 409 and isinstance(json.dumps(e.detail()), str)


# ---- shipped seed content passes the engine's own validation
def test_seed_content_validates():
    cat = json.loads((sy.CONTENT_DIR / "catalogue.json").read_bytes())
    assert cat["courses"]
    for c in cat["courses"]:
        v = max(c["versions"], key=lambda x: x["version"])
        course, qdoc, _sha = sy._read(sy.CONTENT_DIR, c["code"])
        sy.validate_content(c["code"], v["version"], course, qdoc)


def test_validate_rejects_bad_answer_and_thin_check_pool():
    course = {"modules": [{"key": "m1"}]}
    good = [{"key": f"c{i}", "module": "m1", "pool": "check", "kind": "single",
             "options": [{"id": "a"}, {"id": "b"}], "answer": ["a"]} for i in range(3)]
    sy.validate_content("X", 1, course, {"course": "X", "version": 1, "questions": good})
    bad = [dict(good[0], answer=["z"])] + good[1:]
    with pytest.raises(sy.SyncError):
        sy.validate_content("X", 1, course, {"course": "X", "version": 1, "questions": bad})
    with pytest.raises(sy.SyncError):
        sy.validate_content("X", 1, course, {"course": "X", "version": 1, "questions": good[:2]})
    with pytest.raises(sy.SyncError):
        sy.validate_content("X", 2, course, {"course": "X", "version": 1, "questions": good})


# ---- permissions
def test_manage_training_grants():
    for role in ("admin", "platform_admin", "programme_lead"):
        assert has_permission(role, "manage_training"), role
    for role in ("viewer", "steward", "analyst"):
        assert not has_permission(role, "manage_training"), role


def test_reminder_schedule():
    from workers.tasks.academy import reminder_due
    assert [reminder_due(d) for d in (7, 6, 0, -1, -7, -14, -8)] == [True, False, True, False, True, True, False]


# ---- route gating (no database reached: the permission dependency answers first)
ADMIN_GET = ["/admin/catalogue", "/admin/assignments", "/admin/matrix", "/admin/matrix.csv"]
ADMIN_WRITE = [("post", "/admin/assignments", {"course_code": "MER-101", "target_kind": "role", "role_key": "viewer"}),
               ("post", "/admin/reminders", {"only": "overdue"}),
               ("post", f"/admin/enrollments/{uuid.uuid4()}/unlock", None),
               ("post", f"/admin/certificates/{uuid.uuid4()}/revoke", {"reason": "issued in error today"}),
               ("delete", f"/admin/assignments/{uuid.uuid4()}", None)]


@pytest.fixture
def client(monkeypatch):
    from tests.m2_client import make_client
    return make_client(monkeypatch, str(uuid.uuid4()))[1]


@pytest.mark.asyncio
@pytest.mark.parametrize("path", ADMIN_GET)
async def test_admin_reads_403_for_viewer(client, path):
    from tests.m2_client import headers
    r = await client.get("/api/v1/academy" + path, headers=headers("viewer"))
    assert r.status_code == 403


@pytest.mark.asyncio
@pytest.mark.parametrize("method,path,body", ADMIN_WRITE)
async def test_admin_writes_403_for_viewer(client, method, path, body):
    from tests.m2_client import headers
    r = await client.request(method, "/api/v1/academy" + path, json=body, headers=headers("viewer"))
    assert r.status_code == 403


@pytest.mark.asyncio
async def test_strict_bodies_reject_unknown_fields(client):
    from tests.m2_client import headers
    r = await client.post("/api/v1/academy/admin/reminders", json={"only": "overdue", "x": 1}, headers=headers("admin"))
    assert r.status_code == 422
    r = await client.post(f"/api/v1/academy/admin/certificates/{uuid.uuid4()}/revoke", json={"reason": "short"},
                          headers=headers("admin"))
    assert r.status_code == 422
