"""Slice L12: attachments and photos on a SuccessFactors load. Synthetic records only."""
import io
import zipfile

import pandas as pd

from api.services.migration import instance_move as im
from api.services.migration import sf_files as sf

MB = sf.MB


class Target:
    """A fake SF target: Attachment rows it already holds (metadata only), every upsert it is sent."""

    def __init__(self, held=()):
        self.held, self.calls, self.gets = list(held), [], []

    def ping(self):
        return True

    def read_entity_set(self, entity, select=None, filter_expr=None, **_):
        assert entity == "Attachment" and "fileContent" not in select  # never the content
        self.gets.append(filter_expr)
        return pd.DataFrame([{p: h.get(p) for p in select} for h in self.held
                             if f"'{h.get('userId')}'" in filter_expr])

    def upsert(self, entity, records, purge_type="incremental", chunk_size=200, strict_isolate=None):
        self.calls.append((entity, records))
        return [{"index": i, "key": f"{entity}/attachmentId={900 + i}" if entity == "Attachment" else "k",
                 "status": "ok", "http_code": 200, "message": ""} for i, _ in enumerate(records)]


STORE = {"blob/a": b"QUFB", "blob/b": b"QkJC"}


def _att(i, user, name, ref, size=3):
    return (f"attachmentId={i}", {"attachmentId": str(i), "userId": user, "fileName": name, "module": "HRIS",
                                  "fileContent@ref": ref, "fileContent@bytes": size})


def _step(entity, recs, wave):
    return {"entity": entity, "wave": wave, "method": "upsert", "pass": 1, "purge_type": "incremental",
            "batches": [recs]}


def test_an_oversized_photo_is_rejected_before_the_call():
    recs = [("userId=u1|photoType=1", {"userId": "u1", "photoType": 1, "photo@ref": "blob/a",
                                       "photo@bytes": 2 * MB + 1}),
            ("userId=u2|photoType=1", {"userId": "u2", "photoType": 1, "photo@ref": "blob/b", "photo@bytes": 3}),
            ("userId=u2|photoType=2", {"userId": "u2", "photoType": 2, "photo@ref": "blob/b", "photo@bytes": 3}),
            ("userId=u3|photoType=14", {"userId": "u3", "photoType": 14, "width": 800, "height": 600,
                                        "photo@ref": "blob/b", "photo@bytes": 3})]
    t, store = Target(), im.MemoryStore()
    im.load([_step("Photo", recs, 1)], t, store, dry_run=False, fetch=STORE.__getitem__)
    (entity, sent), = t.calls
    assert entity == "Photo" and sent == [{"userId": "u2", "photoType": 1, "photo": "QkJC"}]  # no @bytes, no @ref
    by = {r["key"]: r for r in store.rows}
    assert by["userId=u1|photoType=1"]["status"] == "failed" and "p.311" in by["userId=u1|photoType=1"]["message"]
    assert by["userId=u3|photoType=14"]["status"] == "failed" and "980x580" in by["userId=u3|photoType=14"]["message"]
    # a generated photo type is not sent: SF makes it from LIVE_PROFILE
    assert by["userId=u2|photoType=2"]["status"] == "ok" and "not sent" in by["userId=u2|photoType=2"]["message"]


def test_the_dry_run_reports_the_same_before_anything_is_sent():
    recs = [("p1", {"userId": "u1", "photoType": "LIVE_PROFILE", "photo@bytes": 3 * MB}),
            ("a1", {"userId": "u1", "fileName": "cv.exe", "fileContent@bytes": 3})]
    steps = [_step("Photo", recs[:1], 1), _step("Attachment", recs[1:], 1)]
    im.dry_run_findings(steps, None)
    store = im.MemoryStore()
    im.load(steps, None, store)
    assert {r["key"]: r["status"] for r in store.rows} == {"p1": "failed", "a1": "failed"}
    assert "extension" in next(r for r in store.rows if r["key"] == "a1")["message"]


def test_an_existing_attachment_is_skipped_on_a_re_run_and_links_use_target_ids():
    held = [{"attachmentId": 555, "userId": "u1", "fileName": "a.pdf", "module": "HRIS", "fileSize": 3}]
    atts = [_att(1, "u1", "a.pdf", "blob/a"), _att(2, "u2", "b.pdf", "blob/b")]
    job = [("userId=u1", {"userId": "u1", "attachmentId": "1", "attachment@bytes": 3}),
           ("userId=u2", {"userId": "u2", "attachmentId": "2"}),
           ("userId=u3", {"userId": "u3", "attachmentId": "7"})]
    t, store = Target(held), im.MemoryStore()
    rep = im.load([_step("Attachment", atts, 1), _step("EmpJob", job, 2)], t, store, dry_run=False,
                  fetch=STORE.__getitem__)
    assert rep["status"] == "completed"
    (_, sent_att), (_, sent_job) = t.calls
    # u1's file is in the target already: only u2's is sent, without the source attachmentId
    assert sent_att == [{"userId": "u2", "fileName": "b.pdf", "module": "HRIS", "fileContent": "QkJC"}]
    by = {r["key"]: r for r in store.rows}
    assert by["attachmentId=1"]["status"] == "ok" and "555" in by["attachmentId=1"]["message"]
    # EmpJob links the target's ids: 555 found, 900 answered by the upsert; no id for one never loaded
    assert [r.get("attachmentId") for r in sent_job] == ["555", "900", None]
    assert "attachment@bytes" not in sent_job[0]
    assert "left out" in by["userId=u3"]["message"]


def test_resume_looks_up_attachments_an_earlier_run_loaded():
    held = [{"attachmentId": 777, "userId": "u1", "fileName": "a.pdf", "module": "HRIS", "fileSize": 3}]
    steps = [_step("Attachment", [_att(1, "u1", "a.pdf", "blob/a")], 1),
             _step("PerNationalId", [("n1", {"personIdExternal": "u1", "attachmentId": "1"})], 2)]
    store = im.MemoryStore()
    store.checkpoint(1, "Attachment", 1, 0)  # the attachment batch finished in the earlier run
    t = Target(held)
    im.load(steps, t, store, dry_run=False, fetch=STORE.__getitem__)
    assert t.calls == [("PerNationalId", [{"personIdExternal": "u1", "attachmentId": "777"}])]


def test_two_target_files_matching_one_attachment_fail_it_and_nothing_is_sent():
    held = [{"attachmentId": n, "userId": "u1", "fileName": "a.pdf", "module": "HRIS", "fileSize": 3} for n in (1, 2)]
    t, store = Target(held), im.MemoryStore()
    im.load([_step("Attachment", [_att(1, "u1", "a.pdf", "blob/a")], 1)], t, store, dry_run=False,
            fetch=STORE.__getitem__)
    assert t.calls == [] and store.rows[0]["status"] == "failed"


def test_attachment_limit_is_the_documented_default_and_can_be_set():
    rec = {"userId": "u1", "fileName": "a.pdf", "fileContent@bytes": 6 * MB}
    assert sf.check("Attachment", rec)[0] == "error"
    assert sf.check("Attachment", rec, {"Attachment": 10 * MB}) is None
    assert sf.check("Attachment", {"fileName": "a.pdf"})[0] == "error"  # no owner


def test_zip_paths_become_stored_files():
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        z.writestr("docs/a.pdf", b"AAA")
        z.writestr("big.pdf", b"x" * 20)
    rows = [{"userId": "u1", "fileContent": "docs/a.pdf"}, {"userId": "u2", "fileContent": "missing.pdf"},
            {"userId": "u3", "fileContent": "big.pdf"}]
    put: dict = {}
    issues = sf.zip_files(rows, buf.getvalue(), ["fileContent"], put.__setitem__, "tpl/", max_bytes=10)
    assert [i["row"] for i in issues] == [1, 2]
    ref = rows[0]["fileContent@ref"]
    assert ref.startswith("tpl/") and put[ref] == b"QUFB" and rows[0]["fileContent@bytes"] == 3
    assert "fileContent" not in rows[0]
    assert sf.payload("Attachment", {**rows[0], "fileName": "a.pdf"}, put.__getitem__)["fileContent"] == "QUFB"
