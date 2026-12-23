"""Normalisation against a real database (skipped without MERIDIAN_TEST_DB_URL): context, templates and their four
eyes, the word list, and learning from the ledger and the cleaning audit. Test tenants stay behind on purpose (the
ledger is append-only and a tenant delete would cascade into it)."""
from __future__ import annotations

import json
import os
import uuid

import pytest
from sqlalchemy import text
from sqlalchemy.orm import Session

from api.services import normalisation as svc
from api.services.purge import Actor
from tests import workflow_seed as seed

pytestmark = pytest.mark.skipif(not os.getenv("MERIDIAN_TEST_DB_URL"), reason="requires MERIDIAN_TEST_DB_URL")

BODY = {"parts": [{"part": "noun", "source": "token", "required": True}, {"part": "modifier", "source": "token"}],
        "case": "upper", "abbreviate": True, "max_len": 40}


@pytest.fixture(scope="module", autouse=True)
def _migrated():
    import subprocess

    root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    r = subprocess.run(["alembic", "upgrade", "head"], cwd=root, capture_output=True, text=True,
                       env={**os.environ, "DATABASE_URL_MIGRATE": os.environ["MERIDIAN_TEST_DB_URL"], "PYTHONPATH": root})
    assert r.returncode == 0, r.stderr


@pytest.fixture
def t():
    eng = seed.engine()
    w = seed.seed_tenant(eng)
    ses = Session(eng)
    ses.execute(text("SELECT set_config('app.tenant_id', :t, false)"), {"t": w["tid"]})
    yield ses, w
    ses.rollback()
    ses.close()
    eng.dispose()


def actor(w, who="requester") -> Actor:
    return Actor(user_id=w[who], email=f"{who}@example.com")


def seed_words(ses, w):
    from api.services.tenant_seed import seed_terms
    ses.execute(text("SELECT 1"))
    seed_terms(ses.connection(), w["tid"])
    ses.commit()


def add_template(ses, w, body=BODY, mtype="", group=None, who="requester", activate=True):
    row = svc.save_template(ses, w["tid"], {"name": "T", "material_type": mtype, "material_group": group,
                                            "language": "E", "body": body}, actor(w, who))
    if activate:
        svc.transition_template(ses, w["tid"], row["id"], "in_review", actor(w, who))
        row = svc.transition_template(ses, w["tid"], row["id"], "active", actor(w, "alice"))
    ses.commit()
    return row


def test_context_loads_active_templates_and_words_only(t):
    ses, w = t
    seed_words(ses, w)
    add_template(ses, w)
    add_template(ses, w, mtype="HALB", activate=False)                       # a draft
    svc.propose_term(ses, w["tid"], {"kind": "noun", "term": "gasket"}, actor(w))   # a proposed word
    ses.commit()
    ctx = svc.load_context(ses, w["tid"], None)
    assert [x["material_type"] for x in ctx.templates] == [""]
    assert "gasket" not in ctx.terms["E"].nouns and ctx.terms["E"].abbreviations["stainless steel"] == "SS"
    assert ctx.units is None


def test_most_specific_template_wins():
    tpls = [{"id": "d", "language": "E", "material_type": "", "material_group": None},
            {"id": "t", "language": "E", "material_type": "HALB", "material_group": None},
            {"id": "tg", "language": "E", "material_type": "HALB", "material_group": "G1"},
            {"id": "x", "language": "D", "material_type": "HALB", "material_group": "G1"}]
    f = svc.template_for
    assert f(tpls, "HALB", "G1", "E")["id"] == "tg"
    assert f(tpls, "HALB", "G2", "E")["id"] == "t"
    assert f(tpls, "FERT", "G1", "E")["id"] == "d"
    assert f(tpls, "FERT", None, "F") is None


def test_template_lifecycle_and_four_eyes(t):
    ses, w = t
    a = svc.save_template(ses, w["tid"], {"name": "T", "language": "E", "body": BODY}, actor(w))
    assert a["state"] == "draft" and a["version"] == 1
    svc.transition_template(ses, w["tid"], a["id"], "in_review", actor(w))
    with pytest.raises(svc.Forbidden):
        svc.transition_template(ses, w["tid"], a["id"], "active", actor(w))      # the author
    svc.transition_template(ses, w["tid"], a["id"], "active", actor(w, "alice"))
    b = svc.save_template(ses, w["tid"], {"name": "T2", "language": "E", "body": BODY}, actor(w))
    assert b["version"] == 2
    svc.transition_template(ses, w["tid"], b["id"], "in_review", actor(w))
    svc.transition_template(ses, w["tid"], b["id"], "active", actor(w, "alice"))
    states = {x["id"]: x["state"] for x in svc.list_templates(ses, w["tid"])}
    assert states[a["id"]] == "retired" and states[b["id"]] == "active"
    with pytest.raises(svc.Conflict):
        svc.save_template(ses, w["tid"], {"name": "x"}, actor(w), a["id"])        # not a draft any more


def test_template_source_outside_the_list_is_refused(t):
    ses, w = t
    bad = {**BODY, "parts": [{"part": "attribute", "source": "MARA.ERNAM"}]}
    with pytest.raises(ValueError):
        svc.save_template(ses, w["tid"], {"name": "T", "language": "E", "body": bad}, actor(w))
    with pytest.raises(ValueError):
        svc.save_template(ses, w["tid"], {"name": "T", "language": "E", "body": {**BODY, "max_len": 41}}, actor(w))


def ledger_fix(ses, w, rk, before, after, field="MAKTX"):
    ses.execute(text("""
        INSERT INTO decision_ledger (tenant_id, ledger_seq, prev_hash, row_hash, payload_hash, scope, module, check_id,
               grain, record_key, key_hash, decision, origin, field, value_before, value_after, actor_label,
               source_table, decided_at)
        VALUES (CAST(:t AS uuid), 0, '', '', '', 'prod', 'material', 'MM014', 'MARA', :rk, :kh, 'fix_value', 'steward',
                :f, :b, :a, 'bob', 'test', now())"""),
        {"t": w["tid"], "rk": rk, "kh": uuid.uuid4().bytes, "f": field, "b": before, "a": after})


def test_learn_from_fix_value_proposes_after_min_support(t):
    ses, w = t
    for i in range(4):
        ledger_fix(ses, w, f"M{i}", f"S/STEEL BOLT M{i}", f"SS BOLT M{i}")
    ses.commit()
    assert svc.learn(ses, w["tid"])["proposed"] == 0
    ledger_fix(ses, w, "M9", "S/STEEL NUT M9", "SS NUT M9")
    ses.commit()
    assert svc.learn(ses, w["tid"])["proposed"] == 1
    row = ses.execute(text("SELECT kind, term_key, preferred, support, status, origin FROM normalisation_terms "
                           "WHERE tenant_id = CAST(:t AS uuid) AND origin = 'learned'"), {"t": w["tid"]}).fetchall()
    assert [tuple(r) for r in row] == [("abbreviation", "s/steel", "SS", 5, "proposed", "learned")]


def test_learn_is_incremental_and_idempotent_and_never_activates(t):
    ses, w = t
    for i in range(5):
        ledger_fix(ses, w, f"M{i}", "S/STEEL BOLT", "SS BOLT")
    ses.commit()
    first = svc.learn(ses, w["tid"])
    snap = lambda: ses.execute(text("SELECT term_key, support, against, status FROM normalisation_terms "  # noqa: E731
                                    "WHERE tenant_id = CAST(:t AS uuid) ORDER BY 1"), {"t": w["tid"]}).fetchall()
    before = snap()
    ses.commit()
    assert svc.learn(ses, w["tid"])["status"] == "unchanged"
    assert snap() == before and first["proposed"] == 1
    assert all(r[3] != "active" for r in before)


def test_learn_from_cleaning_override_counts_against(t):
    ses, w = t
    seed_words(ses, w)
    qid = str(uuid.uuid4())
    ses.execute(text("""INSERT INTO cleaning_queue (id, tenant_id, object_type, status, record_key, record_data_before,
                        record_data_after, check_id) VALUES (CAST(:q AS uuid), CAST(:t AS uuid), 'material', 'approved',
                        'M1', CAST(:b AS jsonb), CAST(:a AS jsonb), 'NORM_DESC:x:1')"""),
                {"q": qid, "t": w["tid"], "b": json.dumps({"maktx": "STAINLESS STEEL BOLT"}),
                 "a": json.dumps({"maktx": "STAINLESS BOLT"})})
    ses.execute(text("""INSERT INTO cleaning_audit (tenant_id, queue_id, action, record_key, object_type, metadata_)
                        VALUES (CAST(:t AS uuid), CAST(:q AS uuid), 'approved', 'M1', 'material', CAST(:m AS jsonb))"""),
                {"t": w["tid"], "q": qid, "m": json.dumps({"proposed": {"maktx": "SS BOLT"},
                                                           "edited": {"maktx": "STAINLESS BOLT"}})})
    ses.commit()
    svc.learn(ses, w["tid"])
    r = ses.execute(text("SELECT support, against FROM normalisation_terms WHERE tenant_id = CAST(:t AS uuid) "
                         "AND term_key = 'stainless steel' AND preferred = 'SS'"), {"t": w["tid"]}).one()
    assert tuple(r) == (0, 1)


def test_conflicting_phrases_are_flagged(t):
    ses, w = t
    svc.propose_term(ses, w["tid"], {"kind": "synonym", "term": "sst", "preferred": "stainless steel"}, actor(w))
    svc.propose_term(ses, w["tid"], {"kind": "synonym", "term": "SST", "preferred": "steel"}, actor(w))
    flags = [r[0] for r in ses.execute(text("SELECT conflict FROM normalisation_terms WHERE tenant_id = "
                                            "CAST(:t AS uuid) AND term_key = 'sst'"), {"t": w["tid"]})]
    assert flags == [True, True]


def test_own_proposal_cannot_be_activated_by_proposer(t):
    ses, w = t
    row = svc.propose_term(ses, w["tid"], {"kind": "noun", "term": "gasket"}, actor(w))
    out = svc.decide_terms(ses, w["tid"], [row["id"]], "activate", actor(w))
    assert out == {"updated": 0, "skipped": [{"id": row["id"], "reason": "own_proposal"}]}
    assert svc.decide_terms(ses, w["tid"], [row["id"]], "activate", actor(w, "alice"))["updated"] == 1
    with pytest.raises(svc.Conflict):
        svc.propose_term(ses, w["tid"], {"kind": "noun", "term": "Gasket"}, actor(w))


def test_unit_word_must_be_an_internal_code(t):
    ses, w = t
    with pytest.raises(ValueError):
        svc.propose_term(ses, w["tid"], {"kind": "unit", "term": "stk", "preferred": "NOPE"}, actor(w))
    assert svc.propose_term(ses, w["tid"], {"kind": "unit", "term": "stk", "preferred": "EA"}, actor(w))["status"] == "proposed"


def test_retired_seed_word_stops_applying(t):
    ses, w = t
    seed_words(ses, w)
    assert svc.load_context(ses, w["tid"], None).terms["E"].abbreviations["grade"] == "GR"
    ids = [r[0] for r in ses.execute(text("SELECT id::text FROM normalisation_terms WHERE tenant_id = "
                                          "CAST(:t AS uuid) AND term_key = 'grade'"), {"t": w["tid"]})]
    svc.decide_terms(ses, w["tid"], ids, "retire", actor(w))
    ses.commit()
    assert "grade" not in svc.load_context(ses, w["tid"], None).terms["E"].abbreviations
    seed_words(ses, w)                                                  # a repeat of the seed never brings it back
    assert "grade" not in svc.load_context(ses, w["tid"], None).terms["E"].abbreviations


def test_sensitive_field_is_not_learned(t, monkeypatch):
    ses, w = t
    monkeypatch.setattr(svc, "_sensitive", lambda f: True)
    for i in range(6):
        ledger_fix(ses, w, f"M{i}", "S/STEEL BOLT", "SS BOLT")
    ses.commit()
    assert svc.learn(ses, w["tid"])["proposed"] == 0
