"""OpenLineage payloads for extraction and scoring runs, and the never-raising sender."""
import uuid

from api.services import openlineage as ol

VID = str(uuid.uuid4())
RUN = {"id": VID, "run_at": "2026-12-08T10:00:00+00:00",
       "metadata": {"source": "extraction", "started_at": "2026-12-08T09:00:00+00:00",
                    "downloaded_at": "2026-12-08T09:30:00+00:00",
                    "coverage": [{"table": "MARA", "status": "live", "rows": 10},
                                 {"table": "MARC", "status": "absent"}]},
       "dqs_summary": {"material_master": {"composite_score": 81.5}}}
FIELDS = {"MARA": ["MATNR", "MTART"]}


def test_extraction_and_scoring_events():
    ev = ol.run_payloads("t1", RUN, FIELDS, "KMP")
    assert [(e["job"]["name"], e["eventType"]) for e in ev] == [
        ("meridian.extraction.KMP", "START"), ("meridian.extraction.KMP", "COMPLETE"),
        ("meridian.scoring.KMP", "START"), ("meridian.scoring.KMP", "COMPLETE")]
    for e in ev:
        assert e["schemaURL"] == ol.RUN_EVENT_SCHEMA and e["producer"] == ol.PRODUCER
        assert e["job"]["namespace"] == "meridian://t1"
    ext = ev[1]
    assert ext["run"]["runId"] == str(uuid.uuid5(uuid.UUID(VID), "extraction"))
    assert ext["eventTime"] == "2026-12-08T09:30:00+00:00"
    (src,) = ext["inputs"]
    assert src["namespace"] == "sap://KMP" and src["name"] == "MARA"
    assert src["facets"]["schema"]["fields"] == [{"name": "MATNR"}, {"name": "MTART"}]
    assert src["facets"]["schema"]["_schemaURL"] == ol.SCHEMA_FACET
    (out,) = ext["outputs"]
    assert out["name"] == "KMP.extract.MARA" and out["outputFacets"]["outputStatistics"]["rowCount"] == 10
    score = ev[3]
    assert score["run"]["runId"] == VID and score["inputs"][0]["name"] == "KMP.extract.MARA"
    assert score["outputs"][0]["name"] == "KMP.dqs.material_master"
    assert score["outputs"][0]["facets"]["meridian_dqs"]["composite_score"] == 81.5


def test_extraction_never_downloaded_fails_and_stops():
    run = {**RUN, "metadata": {**RUN["metadata"], "downloaded_at": None}}
    ev = ol.run_payloads("t1", run, FIELDS, "KMP")
    assert [e["eventType"] for e in ev] == ["START", "FAIL"]


def test_scoring_fail_has_no_outputs_and_upload_has_no_extraction():
    ev = ol.run_payloads("t1", {"id": VID, "metadata": {"source": "upload"}, "dqs_summary": {}}, {}, "upload",
                         failed=True)
    assert [e["eventType"] for e in ev] == ["START", "FAIL"]
    assert ev[1]["outputs"] == [] and ev[0]["job"]["name"] == "meridian.scoring.upload"


class R:
    def __init__(self, code):
        self.status_code = code


def test_send_never_raises_and_sets_bearer():
    seen = []

    def post(url, json, headers, timeout):
        seen.append(headers)
        if json["eventType"] == "FAIL":
            raise ConnectionError("down")
        return R(201 if json["eventType"] == "START" else 500)

    evs = [ol.run_event(t, VID, "j", None, [], [], "n") for t in ("START", "COMPLETE", "FAIL")]
    out = ol.send("http://x/api/v1/lineage", "k", evs, post)
    assert out == [{"status": "sent", "code": 201}, {"status": "failed", "code": 500},
                   {"status": "failed", "error": "ConnectionError"}]
    assert seen[0]["Authorization"] == "Bearer k"
    no_key = ol.send("http://x", None, evs[:1], lambda *a, **k: R(200 if "Authorization" not in k["headers"] else 401))
    assert no_key == [{"status": "sent", "code": 200}]


def test_sample_event():
    e = ol.sample_event("t1")
    assert e["eventType"] == "COMPLETE" and e["job"]["name"] == "meridian.test" and uuid.UUID(e["run"]["runId"])
