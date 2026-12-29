"""OpenLineage run events for extraction and scoring, sent to the tenant's lineage endpoint (Marquez, DataHub, etc.).

Off unless the tenant sets an endpoint (tenant_settings key ``openlineage``: ``{"url", "api_key"}``, the key sealed
like a webhook secret). When a run finishes or fails (``webhooks.run_events`` / ``run_failed``) two jobs are reported:

* ``meridian.extraction.<system>``: START at the extraction start and COMPLETE when the download finished (or FAIL
  when it never did). Inputs are the SAP tables the coverage marks ``live`` in namespace ``sap://<system>``, each
  with a schema facet listing the extracted fields (``table_profiles``). Outputs are the same tables in Meridian's
  staging (namespace ``meridian://<tenant>``) with an outputStatistics row count.
* ``meridian.scoring.<system>``: START and then COMPLETE or FAIL. Inputs are the staged tables; outputs are one DQS
  dataset per object, carrying a ``meridian_dqs`` facet with the score.

Events carry names, field names, counts and scores only, never record values. A send is one POST per event with a
5 second timeout and no retry; an endpoint problem is logged and never fails a run. Sandbox tenants send nothing.
The JSON is built here by hand (spec 2-0-2) so no client library is needed.
"""
from __future__ import annotations

import logging
import uuid
from datetime import datetime, timezone
from typing import Any, Callable, Optional

from sqlalchemy import text

SETTING_KEY = "openlineage"
PRODUCER = "https://github.com/VantaX-Org/Meridian"
RUN_EVENT_SCHEMA = "https://openlineage.io/spec/2-0-2/OpenLineage.json#/$defs/RunEvent"
SCHEMA_FACET = "https://openlineage.io/spec/facets/1-1-1/SchemaDatasetFacet.json#/$defs/SchemaDatasetFacet"
STATS_FACET = ("https://openlineage.io/spec/facets/1-0-2/OutputStatisticsOutputDatasetFacet.json"
               "#/$defs/OutputStatisticsOutputDatasetFacet")
DQS_FACET = PRODUCER + "/blob/main/api/services/openlineage.py#meridian_dqs"
TIMEOUT_SECONDS = 5
log = logging.getLogger("meridian.openlineage")


def _facet(schema: str, **body: Any) -> dict:
    return {"_producer": PRODUCER, "_schemaURL": schema, **body}


def dataset(namespace: str, name: str, fields: Optional[list[str]] = None, **facets: dict) -> dict:
    out: dict = {"namespace": namespace, "name": name, "facets": {}}
    if fields:
        out["facets"]["schema"] = _facet(SCHEMA_FACET, fields=[{"name": f} for f in fields])
    for k, v in facets.items():
        out["facets"][k] = v
    return out


def run_event(event_type: str, run_id: str, job: str, at: Optional[str], inputs: list[dict],
              outputs: list[dict], namespace: str) -> dict:
    return {"eventType": event_type, "eventTime": at or datetime.now(timezone.utc).isoformat(),
            "run": {"runId": run_id, "facets": {}}, "job": {"namespace": namespace, "name": job, "facets": {}},
            "inputs": inputs, "outputs": outputs, "producer": PRODUCER, "schemaURL": RUN_EVENT_SCHEMA}


def _iso(v: Any) -> Optional[str]:
    if isinstance(v, datetime):
        return v.isoformat()
    return str(v) if v else None


def run_payloads(tenant_id: str, run: dict, fields_by_table: dict[str, list[str]], system: str,
                 failed: bool = False) -> list[dict]:
    """The events for one analysis version, in send order. Pure: ``run`` is the analysis_versions row
    (id, run_at, metadata, dqs_summary), ``fields_by_table`` the extracted field names per table."""
    meta = run.get("metadata") or {}
    ns = f"meridian://{tenant_id}"
    vid = str(run["id"])
    events: list[dict] = []
    staged: list[dict] = []
    if meta.get("source") == "extraction":
        live = [c for c in meta.get("coverage") or [] if isinstance(c, dict) and c.get("status") == "live"]
        inputs = [dataset(f"sap://{system}", c["table"], fields_by_table.get(c["table"])) for c in live]
        staged = [dataset(ns, f"{system}.extract.{c['table']}", fields_by_table.get(c["table"]))
                  for c in live]
        outputs = [{**d, "outputFacets": {"outputStatistics": _facet(STATS_FACET, rowCount=int(c.get("rows") or 0))}}
                   for d, c in zip(staged, live)]
        rid = str(uuid.uuid5(uuid.UUID(vid), "extraction"))
        job = f"meridian.extraction.{system}"
        done = _iso(meta.get("downloaded_at"))
        events.append(run_event("START", rid, job, _iso(meta.get("started_at")) or _iso(run.get("run_at")),
                                inputs, [], ns))
        events.append(run_event("COMPLETE" if done else "FAIL", rid, job, done, inputs, outputs, ns))
        if not done:
            return events
    summary = run.get("dqs_summary")
    if not isinstance(summary, dict):
        summary = {}
    scored = [dataset(ns, f"{system}.dqs.{m}", None,
                      meridian_dqs=_facet(DQS_FACET, composite_score=s.get("composite_score")))
              for m, s in sorted(summary.items()) if isinstance(s, dict)]
    job = f"meridian.scoring.{system}"
    events.append(run_event("START", vid, job, _iso(meta.get("downloaded_at")) or _iso(run.get("run_at")),
                            staged, [], ns))
    events.append(run_event("FAIL" if failed else "COMPLETE", vid, job, None, staged, [] if failed else scored, ns))
    return events


def load_sync(session, tenant_id: str) -> Optional[dict]:
    """``{"url", "api_key"}`` with the key unsealed, or None when no endpoint is set."""
    from api.services.webhooks import unseal

    row = session.execute(text("SELECT value FROM tenant_settings WHERE tenant_id = :t AND key = :k"),
                          {"t": str(tenant_id), "k": SETTING_KEY}).first()
    cfg = row[0] if row and isinstance(row[0], dict) else {}
    if not cfg.get("url"):
        return None
    key = cfg.get("api_key")
    return {"url": cfg["url"], "api_key": unseal(str(tenant_id), key) if key else None}


def send(url: str, api_key: Optional[str], events: list[dict], post: Optional[Callable[..., Any]] = None) -> list[dict]:
    """POST each event; one result per event (``status`` sent/failed, ``code`` or ``error``). Never raises."""
    from api.services import outbound_url

    post = post or outbound_url.post  # address checked at send time, no redirects
    headers = {"Content-Type": "application/json", **({"Authorization": f"Bearer {api_key}"} if api_key else {})}
    out = []
    for ev in events:
        try:
            r = post(url, json=ev, headers=headers, timeout=TIMEOUT_SECONDS)
            ok = 200 <= r.status_code < 300
            out.append({"status": "sent" if ok else "failed", "code": r.status_code})
        except Exception as e:  # noqa: BLE001 - lineage is best effort
            out.append({"status": "failed", "error": type(e).__name__})
    return out


def emit_run(session, tenant_id: str, version_id: str, failed: bool = False,
             post: Optional[Callable[..., Any]] = None) -> int:
    """Send the run's events when an endpoint is set. Returns how many were accepted. Never raises."""
    from api.services.sandbox import held_back_sync
    from api.services.webhooks import _system_name

    try:
        with session.begin_nested():  # a failed read never aborts the caller's transaction
            cfg = load_sync(session, tenant_id)
            if cfg is None:
                return 0
            run = session.execute(text(
                "SELECT id::text AS id, run_at, metadata, dqs_summary FROM analysis_versions "
                "WHERE id = CAST(:v AS uuid) AND tenant_id = :t"), {"v": version_id, "t": str(tenant_id)}).mappings().first()
            if run is None or held_back_sync(session, tenant_id, "openlineage", "run", version_id):
                return 0
            sid = (run["metadata"] or {}).get("system_id")
            system = _system_name(session, tenant_id, sid) or sid or "upload"
            profiles = session.execute(text(
                "SELECT table_name, profile FROM table_profiles WHERE tenant_id = :t AND version_id = CAST(:v AS uuid)"),
                {"t": str(tenant_id), "v": version_id}).all()
        fields = {t: sorted((p or {}).get("columns", {})) for t, p in profiles if isinstance(p, dict)}
        results = send(cfg["url"], cfg["api_key"], run_payloads(str(tenant_id), dict(run), fields, system, failed), post)
        bad = [r for r in results if r["status"] != "sent"]
        if bad:
            log.warning(f"openlineage: {len(bad)} of {len(results)} events for {version_id} not accepted: {bad[0]}")
        return len(results) - len(bad)
    except Exception as e:  # noqa: BLE001 - lineage never fails a run
        log.warning(f"openlineage events for {version_id} not sent: {type(e).__name__}")
        return 0


def sample_event(tenant_id: str) -> dict:
    """A single COMPLETE event for job ``meridian.test``, to check the endpoint accepts Meridian's events."""
    return run_event("COMPLETE", str(uuid.uuid4()), "meridian.test", None, [], [], f"meridian://{tenant_id}")
