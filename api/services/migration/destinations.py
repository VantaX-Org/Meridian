"""The load contract: one class per SAP destination, the ten stages of a load on each, one registry.

Every destination Meridian writes to states, for each of the ten stages (``STAGES``: extract, canonical, clean,
target map, rules, dry run, approve, load, reconcile, undo), one of three things:

* a method on its class: the stage is implemented here and served by the route family
  ``/api/v1/runs/{run_id}/load/{destination}/{stage}`` (api/routes/loads.py);
* ``Delegated(ref, note)``: the stage is implemented once elsewhere (the shared analysis pipeline, or a destination's
  own resumable route family such as the SuccessFactors move); ``ref`` is the importable code that does it;
* ``NotApplicable(reason)``: the stage does not exist for this destination, with the reason in the user's words (for
  example SAP documents no reversal Meridian could run).

tests/test_destination_contract.py holds every class to this: each stage of each destination is one of the three,
every ``Delegated`` ref imports, and the registry answers every system type Meridian knows.

Destination choice is a registry lookup (``get``, ``for_system``, ``rules_for``), never ``if``/``elif`` on
``system_type``. The live write itself still passes only through api/services/live_write_gate.py ``opened``
(tests/test_live_write_gate_coverage.py). Refusals raise ``LoadRefused`` (a LiveWriteRefused: an HTTP status and the
reason), never HTTPException, so the same code runs in a request and in the Celery worker
(workers/tasks/run_destination_load.py).

The SAP mechanisms and their sources stay in each destination module (sap/s4_load.py, sap/ariba_load.py,
sap/concur_load.py, sap/fieldglass.py, api/services/migration/staging_load.py, sap/bapi_writeback.py,
api/services/migration/instance_move.py); this module only arranges them into one contract.
"""
from __future__ import annotations

import hashlib
import uuid
from dataclasses import dataclass
from typing import Any, Callable, ClassVar, Optional, Union

from sqlalchemy import text

from api.services.live_write_gate import LiveWriteRefused
from api.services.migration import load_ledger as ledger

STAGES: tuple[str, ...] = ("extract", "canonical", "clean", "target_map", "rules", "dry_run", "approve", "load",
                           "reconcile", "undo")
MAX_RECORDS = 50_000  # per call (dry run, load, reconcile)
RECORD_CAP = 500      # per-record findings and results returned per set


@dataclass(frozen=True)
class Delegated:
    """The stage is implemented by ``ref`` (a dotted path to a function, task or route), not by this class."""
    ref: str
    note: str


@dataclass(frozen=True)
class NotApplicable:
    """The stage does not exist for the destination; ``reason`` says why."""
    reason: str


Stage = Union[Callable[..., Any], Delegated, NotApplicable]


class LoadRefused(LiveWriteRefused):
    """A load-contract refusal (no target rules yet, wrong target type, records not the approved ones): the HTTP
    status and the reason. A LiveWriteRefused, so api/main.py and ``refused_as_http`` answer it the same way."""

    def __init__(self, status: int, detail: str) -> None:
        super().__init__(status, detail, "load")


# ── stages the analysis run implements once for every run-based destination ─────────────────────────────────────

EXTRACT_RUN = Delegated("workers.tasks.run_migration.run_migration",
                        "the migration run extracts the source (POST /api/v1/migration/analyze)")
CANONICAL_PACK = Delegated("api.services.migration.mapping_packs.to_canonical",
                           "a mapping pack maps the source into a canonical model that names no destination")
CLEAN_RUN = Delegated("workers.tasks.run_migration.run_migration",
                      "the run's rule checks and the approved remediation fixes clean the run's tables")
TARGET_MAP_PACK = Delegated("api.services.migration.mapping_packs.to_target",
                            "the pack's target map (sap/dictionaries/mapping_packs/targets) shapes the records")
APPROVE_RECORDS = Delegated("api.routes.migration.decide_load_approval",
                            "a second user approves the dry run's records_sha256 (POST /api/v1/migration/runs/{id}/"
                            "load-approval with workbook_sha256); the approval pins the stored payload")
NO_TARGET_MAP = NotApplicable("No shipped target map: the records arrive in SAP's documented layouts through the "
                              "destination's collection template, which is the target shape.")


NOT_STORED = "The approved records of this load are not stored; run the dry run and the approval again."


def _need_records(records: dict) -> None:
    if sum(len(v) for v in records.values()) > MAX_RECORDS:
        raise LoadRefused(413, f"At most {MAX_RECORDS} records per call.")


def run_row(s: Any, tenant_id: str, run_id: Any) -> Any:
    """The migration run, refused unless it has finished analysing and has a target (as staging_load._run)."""
    run = s.execute(text("SELECT * FROM migration_runs WHERE id = CAST(:r AS uuid) AND tenant_id = CAST(:t AS uuid)"),
                    {"r": str(run_id), "t": str(tenant_id)}).fetchone()
    if run is None:
        raise LoadRefused(404, "Run not found.")
    if run.status not in ("analysed", "exported"):
        raise LoadRefused(409, "The run has not finished analysing.")
    if not run.dest_system_id:
        raise LoadRefused(409, "The run has no target system.")
    return run


def system_row(s: Any, sid: Any) -> dict:
    """The sap_systems row check_safety and the PRD check read; {} for a run without that system."""
    if not sid:
        return {}
    row = s.execute(text("SELECT id, name, system_type, host, client, sysnr, base_url, company_id, migration_target, "
                         "environment FROM sap_systems WHERE id = CAST(:s AS uuid)"), {"s": str(sid)}).mappings().first()
    return dict(row) if row else {"id": str(sid)}


def _rules_of(s: Any, tenant_id: str, system_id: str) -> dict:
    from api.services import sf_target_rules_store as store
    return store.load(s, tenant_id, system_id)



class Destination:
    """One SAP write target. Subclasses set ``name``, ``label``, ``system_types``, ``gate_kind`` and every entry of
    ``STAGES`` (a method, ``Delegated`` or ``NotApplicable``). The base class sets no stage, so a destination that
    forgets one fails the contract test instead of inheriting a default."""

    name: ClassVar[str]
    label: ClassVar[str]
    system_types: ClassVar[tuple[str, ...]]
    gate_kind: ClassVar[Optional[str]] = None   # live_write_gate.POLICIES key of its write
    rules_source: ClassVar[Optional[str]] = None  # the generator of its target rules (sf_target_rules.RULE_SOURCES)
    ledger: ClassVar[str] = "load_records"
    audit_action: ClassVar[str] = ""            # the audit_log action of its dry run, load and reconcile
    dry_label: ClassVar[str] = ""               # the staging_filled name prefix of a dry run
    unknown_key: ClassVar[str] = "unknown_columns"
    name_cap: ClassVar[int] = 180               # characters of the set counts in that name

    # the ten stages: annotated only, so a subclass that leaves one out has no value for it (the contract test)
    extract: Any
    canonical: Any
    clean: Any
    target_map: Any
    rules: Any
    dry_run: Any
    approve: Any
    load: Any
    reconcile: Any
    undo: Any

    @classmethod
    def stage(cls, name: str) -> Stage:
        if name not in STAGES:
            raise KeyError(name)
        return getattr(cls, name)

    @classmethod
    def implements(cls, name: str) -> bool:
        return callable(cls.stage(name))

    @classmethod
    def contract(cls) -> dict:
        """Every stage as {status: implemented | delegated | not_applicable, ref or reason}: what GET /runs/{id}/load
        shows and what a reviewer reads."""
        out = {}
        for st in STAGES:
            v = cls.stage(st)
            if isinstance(v, NotApplicable):
                out[st] = {"status": "not_applicable", "reason": v.reason}
            elif isinstance(v, Delegated):
                out[st] = {"status": "delegated", "ref": v.ref, "note": v.note}
            else:
                out[st] = {"status": "implemented", "ref": f"{cls.__module__}.{cls.__name__}.{st}"}
        return out

    # ── helpers a run-based destination shares ──

    def hash(self, records: dict) -> str:
        from sap.cloud_layouts import records_hash
        return records_hash(records)

    def approval_record(self, out: dict, prev: Optional[dict], by: Optional[str]) -> dict:
        """What migration_runs.staging_filled keeps of a dry run for its approver (no field value). A re-check of the
        same records keeps the first time, so an approval given in between still stands."""
        sha, sets = out["records_sha256"], out["sets"]
        return {"sha256": sha,
                "name": self.dry_label + ", ".join(f"{k} {v['records']}" for k, v in sets.items())[:self.name_cap],
                "by": by, "at": prev["at"] if prev and prev.get("sha256") == sha else ledger.now_iso(),
                "tables": {k: v["records"] for k, v in sets.items()}, "ok": out["ok"],
                "checks_failed": sum(1 for v in sets.values() if v.get("error") or v.get(self.unknown_key))
                + len(out.get("route_conflicts") or []),
                "target_errors": sum(v.get("errors", 0) for v in sets.values()),
                "target_warnings": sum(v.get("warnings", 0) for v in sets.values())}

    def check_dry_run(self, s: Any, tenant_id: str, run_id: Any, records: dict, by: Optional[str]) -> tuple[dict, dict]:
        """The dry run, kept for the approver: (the dry run, the staging_filled record). Stores the records under
        their sha256 (load_payloads) so the approval names a payload Meridian holds."""
        _need_records(records)
        out = self.dry_run(s, tenant_id, run_id, records)
        prev = s.execute(text("SELECT staging_filled FROM migration_runs WHERE id = CAST(:r AS uuid) "
                              "AND tenant_id = CAST(:t AS uuid)"), {"r": str(run_id), "t": str(tenant_id)}).scalar()
        rec = self.approval_record(out, prev, by)
        import json
        s.execute(text("UPDATE migration_runs SET staging_filled = CAST(:j AS jsonb) WHERE id = CAST(:r AS uuid) "
                       "AND tenant_id = CAST(:t AS uuid)"),
                  {"j": json.dumps(rec), "r": str(run_id), "t": str(tenant_id)})
        ledger.put_payload(s, tenant_id, run_id, self.name, records, out["records_sha256"], by)
        s.commit()
        return out, rec

    def read_back(self, s: Any, tenant_id: str, run_id: Any, records: dict) -> dict:
        """The destination's reconcile on a connected target (read only): the sap_reconcile.Plan shape."""
        raise NotImplementedError

    def load_job(self, s: Any, tenant_id: str, job: dict) -> dict:
        """The worker's send of a queued load job (workers/tasks/run_destination_load.py): the approved payload read
        by its sha256 (load_payloads), then the destination's load, which passes the live-write gate again."""
        raise NotImplementedError

    reconcile_source: ClassVar[str] = ""

    def reconcile_run(self, s: Any, tenant_id: str, run_id: Any, sent: Optional[dict], by: Optional[str]) -> dict:
        """Reconcile against the approved payload of the run's last load (load_ledger.reconcile_payload), never
        against records a caller asserts; keep the result per destination (load_reconciliations) and on the run."""
        from api.services.migration import sap_reconcile
        if sent:
            _need_records(sent)
        try:
            sha, records = ledger.reconcile_payload(s, tenant_id, run_id, self.name, sent, self.hash, by)
        except ledger.PayloadRefused as e:
            raise LoadRefused(409, str(e)) from e
        res = self.read_back(s, tenant_id, run_id, records)
        out = {**sap_reconcile.public(res, RECORD_CAP), "source": self.reconcile_source, "by": by,
               "at": ledger.now_iso(), "destination": self.name, "records_sha256": sha}
        ledger.save_reconcile(s, tenant_id, run_id, self.name, sha, out)
        s.commit()
        return out

    def _read_only(self, s: Any, tenant_id: str, run: Any, target: dict) -> Any:
        """A connection for a read-back: never a PRD target, never the source (target_refusal, write=False)."""
        from api.services.golden_writeback import connect_system
        from api.services.live_write_gate import target_refusal
        why = target_refusal(system_row(s, run.source_system_id), target, write=False)
        if why:
            raise LoadRefused(409, why)
        return connect_system(s, tenant_id, str(run.dest_system_id))


# ── rule sources: which generator makes a destination's target rules (api/routes/sf_target_rules.py RULE_SOURCES)

FG_CONNECTORS_SQL = text("SELECT object, connector_name, download_name, version, type_header, template "
                         "FROM fieldglass_connectors WHERE tenant_id = CAST(:t AS uuid) AND system_id = CAST(:s AS uuid)")


def fg_stored(rows: Any) -> dict[str, dict]:
    return {r[0]: {"connector_name": r[1], "download_name": r[2], "version": r[3], "type_header": r[4],
                   "template": r[5]} for r in rows}


def _rules_stage(source: str, what: str) -> Delegated:
    return Delegated("api.routes.sf_target_rules.generate_target_rules",
                     f"POST /api/v1/systems/{{id}}/target-rules generates them from {what} (rule source {source!r})")


# ── the destinations ─────────────────────────────────────────────────────────────────────────────────────────────


class SuccessFactors(Destination):
    """SuccessFactors instance move: a plan of waves, loaded by a resumable worker with checkpoints and
    before-images (api/services/migration/instance_move.py, api/routes/instance_move.py)."""

    name = "successfactors"
    label = "SAP SuccessFactors"
    system_types = ("successfactors",)
    gate_kind = "instance_move"
    ledger = "move_record_status"
    rules_source = "sf"
    rules = _rules_stage("sf", "the cached $metadata and live values (sap/sf_target_rules.py)")

    extract = Delegated("workers.tasks.run_instance_move._prepare",
                        "the move reads a full-history download of the source, never the latest analysis")
    canonical = CANONICAL_PACK
    clean = Delegated("api.services.migration.instance_move.cleanse",
                      "a cleansed move takes high-confidence proposals; steward and workbook values win")
    target_map = Delegated("api.services.migration.instance_move.build_move_plan",
                           "targets/successfactors.yaml: its entities and its load_order stages (SF_MOVE_STAGES)")
    dry_run = Delegated("workers.tasks.run_instance_move.preflight_move",
                        "POST /api/v1/migration/move/plans/{id}/preflight and a dry-run move run")
    approve = Delegated("api.routes.instance_move.decide_live_approval",
                        "POST /api/v1/migration/move/plans/{id}/live-approval, bound to the plan hash")
    load = Delegated("workers.tasks.run_instance_move.run_move",
                     "POST /api/v1/migration/move/plans/{id}/runs: a resumable Celery run with checkpoints")
    reconcile = Delegated("workers.tasks.run_instance_move.reconcile_move",
                          "POST /api/v1/migration/move/plans/{id}/reconcile")
    undo = Delegated("api.routes.instance_move.start_undo",
                     "from before-images, as a new move run behind its own approval")


class CockpitStaging(Destination):
    """ECC and S/4HANA on-premise: the Migration Cockpit staging tables on one of three paths (``paths``; api/routes/
    staging_load.py PATHS): the Cockpit's own template file handed off for upload in the Cockpit (the default), SQL
    into the remote SAP HANA staging schema (api/services/migration/staging_hana.py), or the customer's legacy
    staging function module (api/services/migration/staging_load.py). The writers are those modules'; this class
    only registers their stages. The S/4HANA Cloud Cockpit (SAP_COM_0678) takes the same routes and paths; its
    target rules stay the S/4HANA Cloud destination's."""

    name = "staging"
    label = "Migration Cockpit staging tables"
    system_types = ("ecc", "s4hana_onprem", "ewm")
    gate_kind = "staging_load"
    rules_source = "abap"
    rules = _rules_stage("abap", "the DDIC, the bundle overlaid with the latest snapshot (sap/ddic_target_rules.py)")
    audit_action = "staging_load"
    # the load of each staging path (the route's ``path``); a real load runs in the worker (load_job)
    paths: ClassVar[dict[str, Delegated]] = {
        "cockpit_file": Delegated("api.routes.staging_load.staging_cockpit_file",
                                  "POST /api/v1/migration/runs/{id}/staging/template/cockpit-file: the approved "
                                  "workbook as the Cockpit's own template file, uploaded in the Cockpit by a person"),
        "hana_sql": Delegated("api.services.migration.staging_hana.HanaSqlWriter",
                              "POST /api/v1/runs/{id}/load/staging/load with path hana_sql: a worker job that INSERTs "
                              "into the remote SAP HANA staging schema in one transaction (KBA 3588725)"),
        "function_module": Delegated("api.services.migration.staging_load.load",
                                     "POST /api/v1/runs/{id}/load/staging/load with path function_module: a worker "
                                     "job that calls the customer's legacy staging function module (refused under "
                                     "released and classic)"),
    }

    extract = EXTRACT_RUN
    canonical = CANONICAL_PACK
    clean = CLEAN_RUN
    target_map = Delegated("api.services.migration.move_join.object_order",
                           "targets/sap_*.yaml and the Migration Cockpit objects and order (move_join)")
    dry_run = Delegated("api.routes.staging_load.staging_dry_run",
                        "GET /api/v1/migration/runs/{id}/staging (and POST .../staging/filled for a workbook)")
    approve = Delegated("api.routes.migration.decide_load_approval",
                        "the run's four-eyes decision, or the filled workbook's bytes")
    def load(self, s: Any, tenant_id: str, run_id: Any, payload: bytes, options: dict, starter: Optional[str],
             job_id: Optional[str] = None) -> dict:
        """The approved staging payload (the filled workbook's bytes, or the rows' document the dry run kept) sent on
        its path, hana_sql or function_module, in the worker: api/routes/staging_load.py ``send_job`` validates and
        test-runs every table, then writes behind the live-write gate (the run's lock, the approval of exactly this
        payload on the target as it is now) and keeps each table in load_records. The Cockpit file hand-off writes
        nothing and stays a download (``paths``). The old routes POST /api/v1/migration/runs/{id}/staging/load and
        .../staging/filled/load queue the same job."""
        from api.routes.staging_load import send_job
        return send_job(tenant_id, run_id, payload, options, starter, job_id)

    def load_job(self, s: Any, tenant_id: str, job: dict) -> dict:
        data = ledger.raw(s, tenant_id, job["records_sha256"])
        if data is None:
            raise LoadRefused(409, NOT_STORED)
        return self.load(s, tenant_id, job["run_id"], data, job["options"], job["started_by"], job["job_id"])

    reconcile = Delegated("api.routes.staging_load.staging_reconcile", "POST /api/v1/migration/runs/{id}/staging/reconcile")
    undo = Delegated("api.routes.sap_load_reconcile.draft_undo",
                     "POST /api/v1/sap-loads/staging/{id}/undo: a draft write-back batch, with the records that "
                     "cannot be undone listed (sap_reconcile.STAGING)")


class BapiWriteback(Destination):
    """ECC and S/4HANA on-premise: approved field fixes and creates through BAPIs, simulated then committed
    (sap/bapi_writeback.py, sap/bapi_create.py)."""

    name = "bapi"
    label = "BAPI write-back and create"
    system_types = ("ecc", "s4hana_onprem")
    gate_kind = "batch_writeback"
    ledger = "writeback_run_records"

    extract = EXTRACT_RUN
    canonical = NotApplicable("A write-back corrects fields of records in their system of record; no canonical "
                              "model stands between them.")
    clean = Delegated("api.routes.remediation.approve_batch", "the fixes are the remediation batch's approved items")
    target_map = Delegated("sap.bapi_writeback.plan_field", "each fixed field is planned onto its BAPI structure")
    rules = NotApplicable("The rules are the analysis checks whose findings the fixes answer; a write-back has no "
                          "target rules of its own.")
    dry_run = Delegated("api.routes.writeback.check_batch_writeback",
                        "POST /api/v1/writeback/batches/{id}/check: BAPI simulate, nothing committed")
    approve = Delegated("api.routes.remediation.approve_batch",
                        "the batch approval binds the items' sha256; creates go through the change-request workflow")
    load = Delegated("api.routes.writeback.send_batch_writeback",
                     "POST /api/v1/writeback/batches/{id}/send: a resumable Celery run")
    reconcile = Delegated("api.routes.sap_load_reconcile.reconcile_load",
                          "GET /api/v1/sap-loads/writeback/{id}/reconcile")
    undo = Delegated("api.routes.sap_load_reconcile.draft_undo",
                     "POST /api/v1/sap-loads/writeback/{id}/undo: a draft undo batch with its own approval")


class EwmFile(Destination):
    """EWM warehouse data as SAP's own upload files (api/routes/ewm_load.py). Meridian writes nothing to EWM."""

    name = "ewm_file"
    label = "EWM upload file"
    system_types = ("ewm",)
    rules_source = "abap"
    rules = _rules_stage("abap", "the DDIC of the EWM system (sap/ddic_target_rules.py)")

    extract = EXTRACT_RUN
    canonical = CANONICAL_PACK
    clean = CLEAN_RUN
    target_map = Delegated("api.routes.ewm_load.ewm_file_template",
                           "the EWM upload file layout (POST /api/v1/migration/runs/{id}/ewm/file-template)")
    dry_run = Delegated("api.routes.ewm_load.ewm_file_check", "POST /api/v1/migration/runs/{id}/ewm/file/check")
    approve = NotApplicable("Meridian writes nothing to EWM: the customer uploads the file in SAP's own upload, so "
                            "there is no write to approve.")
    load = NotApplicable("Meridian writes nothing to EWM: the customer uploads the file in SAP's own upload "
                         "(docs/load/gaps.md R11).")
    reconcile = Delegated("api.routes.ewm_load.ewm_reconcile", "bins and quants read back (sap_reconcile)")
    undo = NotApplicable("No remote-enabled reversal of the EWM upload is documented; stock is reversed in SAP only "
                         "by a posting, which Meridian does not make.")


class _RunLoad(Destination):
    """A destination whose dry run, load and reconcile run here on target-shaped records of a migration run."""

    extract = EXTRACT_RUN
    canonical = CANONICAL_PACK
    clean = CLEAN_RUN
    approve = APPROVE_RECORDS

    def send(self, s: Any, tenant_id: str, run: Any, source: dict, records: dict, options: dict,
             starter: Optional[str], sha: str, job_id: Optional[str]) -> dict:
        raise NotImplementedError

    def load(self, s: Any, tenant_id: str, run_id: Any, records: dict, options: dict, starter: Optional[str],
             job_id: Optional[str] = None) -> dict:
        """The dry run again on the approved records, then the send through the live-write gate (the switch, the
        sandbox, PRD and check_safety, the approval of these records on this target, the run's lock,
        auth_preflight), then one ledger row per record."""
        from api.services import live_write_gate as gate
        _need_records(records)
        run = run_row(s, tenant_id, run_id)
        source = system_row(s, run.source_system_id)
        why = gate.target_refusal(source, system_row(s, run.dest_system_id), write=True)
        if why:
            raise gate.LiveWriteRefused(409, why, "target")
        return self.send(s, tenant_id, run, source, records, options, starter, self.hash(records), job_id)

    def load_job(self, s: Any, tenant_id: str, job: dict) -> dict:
        records = ledger.payload(s, tenant_id, job["records_sha256"])
        if records is None:
            raise LoadRefused(409, NOT_STORED)
        return self.load(s, tenant_id, job["run_id"], records, job["options"], job["started_by"], job["job_id"])


class S4HanaCloud(_RunLoad):
    """S/4HANA Cloud Public Edition through its released OData APIs (sap/s4_load.py)."""

    name = "s4hana_cloud"
    label = "S/4HANA Cloud (OData)"
    system_types = ("s4hana_cloud",)
    gate_kind = "s4_load"
    audit_action = "s4_load"
    dry_label = "OData records: "
    unknown_key = "unknown_properties"
    reconcile_source = "odata"
    rules_source = "odata"
    rules = _rules_stage("odata", "the $metadata of the released OData services stored with the system "
                                  "(sap/s4_catalogue.py, sap/s4_target_rules.py)")

    target_map = Delegated("api.services.migration.s4_templates.prefill_rows",
                           "targets/s4hana_cloud.yaml, btp.yaml and the collection template of the loadable sets")
    undo = NotApplicable("An OData load has no undo in Meridian yet: a created record is removed, and an updated one "
                         "put back, in S/4HANA Cloud by the customer (sap/s4_load.py NO_UNDO).")

    def _context(self, s: Any, tenant_id: str, run_id: Any) -> tuple[Any, dict, dict, list[dict], dict, dict]:
        """(run, target row, merged catalogue, rules, value lists, service paths) of the run's OData target."""
        from api.services import s4_service_documents as s4docs
        from sap.s4_catalogue import merge
        from sap.s4_load import merged_values, service_paths
        run = run_row(s, tenant_id, run_id)
        target = system_row(s, run.dest_system_id)
        if target.get("system_type") not in self.system_types:
            raise LoadRefused(422, f"The run's target is not an {self.label} system.")
        p = {"t": str(tenant_id), "s": str(run.dest_system_id)}
        docs = [d for d in s4docs.documents(s.execute(s4docs.SELECT_SQL, p).fetchall()) if d["edmx"]]
        if not docs:
            raise LoadRefused(409, "The target has no service document yet: add or refresh them.")
        rules = _rules_of(s, tenant_id, str(run.dest_system_id))["rules"]
        if not rules:
            raise LoadRefused(409, "The target has no target rules yet: generate them first.")
        values = merged_values([tuple(r) for r in s.execute(s4docs.VALUES_SQL, p).fetchall()])
        return run, target, merge(docs), rules, values, service_paths(docs)

    def _dry(self, cat: dict, rules: list[dict], values: dict, records: dict) -> dict:
        from sap import s4_load
        out = s4_load.dry_run(cat, rules, records, values)
        out["records"] = {k: dict(list(v.items())[:RECORD_CAP]) for k, v in out["records"].items()}
        out["records_sha256"] = self.hash(records)
        return out

    def dry_run(self, s: Any, tenant_id: str, run_id: Any, records: dict) -> dict:
        _, _, cat, rules, values, _ = self._context(s, tenant_id, run_id)
        return self._dry(cat, rules, values, records)

    def send(self, s: Any, tenant_id: str, run: Any, source: dict, records: dict, options: dict,
             starter: Optional[str], sha: str, job_id: Optional[str]) -> dict:
        from api.services import live_write_gate as gate
        from sap import s4_load
        from sap.base import SAPConnectorError
        _, _, cat, rules, values, paths = self._context(s, tenant_id, run.id)
        dry = self._dry(cat, rules, values, records)
        if not dry["ok"]:
            return {"status": "refused", "reason": "The dry run found errors: nothing was sent.", "dry_run": dry}
        try:
            with gate.opened(s, self.gate_kind or "s4_load", tenant_id, target_id=run.dest_system_id,
                             subject=str(run.id), source=source, approval=gate.load_approval(s, tenant_id, run.id, sha),
                             starter=starter, content_sha256=sha) as conn:
                got = s4_load.load(conn, cat, paths, records, int(options.get("changeset_size") or 1),
                                   fmt=options.get("batch_format") or "multipart")
        except SAPConnectorError as e:
            raise LoadRefused(502, f"Target system: {e}"[:300]) from e
        ledger.store(s, tenant_id, run.id, self.name, got["records"], payload_sha256=sha, job_id=job_id)
        s.commit()
        return {"status": "completed", "sets": got["sets"], "records": got["records"][:RECORD_CAP],
                "records_truncated": len(got["records"]) > RECORD_CAP, "test_run": s4_load.NO_TEST_RUN}

    def read_back(self, s: Any, tenant_id: str, run_id: Any, records: dict) -> dict:
        from sap import s4_load
        from sap.base import SAPConnectorError
        run, target, cat, _, _, paths = self._context(s, tenant_id, run_id)
        loaded = ledger.loaded(s, tenant_id, run_id, self.name)
        conn = None
        try:
            conn = self._read_only(s, tenant_id, run, target)
            return dict(s4_load.reconcile(conn, cat, paths, records, loaded))
        except SAPConnectorError as e:
            raise LoadRefused(502, f"Target system: {e}"[:300]) from e
        finally:
            if conn is not None:
                conn.close()

    def reconcile(self, s: Any, tenant_id: str, run_id: Any, sent: Optional[dict], by: Optional[str]) -> dict:
        return self.reconcile_run(s, tenant_id, run_id, sent, by)


class Btp(S4HanaCloud):
    """SAP BTP OData services, loaded by the same OData loader as S/4HANA Cloud (sap/s4_load.py)."""

    name = "btp"
    label = "SAP BTP (OData)"
    system_types = ("btp",)
    target_map = Delegated("api.services.migration.s4_templates.prefill_rows",
                           "targets/btp.yaml and the collection template of the loadable sets")


class _CloudLayouts(_RunLoad):
    """Ariba and Concur: SAP's documented import files and APIs (sap/cloud_layouts.py)."""

    gate_kind = "cloud_load"
    audit_action = "cloud_load"
    rules_source = "layouts"
    rules = _rules_stage("layouts", "SAP's documented import and API layouts (sap/cloud_layouts.py)")
    layout_hash: ClassVar[str]

    def module(self) -> Any:
        raise NotImplementedError

    def _context(self, s: Any, tenant_id: str, run_id: Any) -> tuple[Any, dict, list[dict]]:
        run = run_row(s, tenant_id, run_id)
        target = system_row(s, run.dest_system_id)
        if target.get("system_type") not in self.system_types:
            raise LoadRefused(422, f"The run's target is not an {self.label} system.")
        rules = _rules_of(s, tenant_id, str(run.dest_system_id))["rules"]
        if not rules:
            raise LoadRefused(409, "The target has no target rules yet: generate them first.")
        return run, target, rules

    name_cap = 170

    def _checks(self, s: Any, tenant_id: str, run: Any, rules: list[dict], records: dict) -> dict:
        raise NotImplementedError

    def _dry(self, s: Any, tenant_id: str, run: Any, rules: list[dict], records: dict) -> dict:
        out = self._checks(s, tenant_id, run, rules, records)
        out["records"] = {o: dict(list(v.items())[:RECORD_CAP]) for o, v in out["records"].items()}
        out["records_sha256"] = self.hash(records)
        out["system_type"] = self.name
        return out

    def dry_run(self, s: Any, tenant_id: str, run_id: Any, records: dict) -> dict:
        run, _, rules = self._context(s, tenant_id, run_id)
        return self._dry(s, tenant_id, run, rules, records)

    def api_records(self, records: dict) -> dict:
        got = {o: v for o, v in records.items() if o in self.module().API_OBJECTS and v}
        if not got:
            raise LoadRefused(422, "No record here loads through an SAP API: Ariba's Suppliers and contacts, and "
                                   "Concur's employee file, go by file import (POST .../cloud-load/files).")
        return got

    def before_send(self, s: Any, tenant_id: str, run: Any, api: dict) -> None:
        """What must stand before anything is sent (Concur's route claim); nothing by default."""

    def send(self, s: Any, tenant_id: str, run: Any, source: dict, records: dict, options: dict,
             starter: Optional[str], sha: str, job_id: Optional[str]) -> dict:
        from api.services import live_write_gate as gate
        from sap.base import SAPConnectorError
        _, _, rules = self._context(s, tenant_id, run.id)
        dry = self._dry(s, tenant_id, run, rules, records)
        if not dry["ok"]:
            return {"status": "refused", "reason": "The dry run found errors: nothing was sent.", "dry_run": dry}
        api = self.api_records(records)
        m = self.module()
        approval = gate.load_approval(s, tenant_id, run.id, sha)
        # every guard before the claim: a refused load claims no user for the UPS route
        gate.check(s, "cloud_load", tenant_id, target_id=run.dest_system_id, subject=str(run.id), source=source,
                   approval=approval, starter=starter, content_sha256=sha)
        self.before_send(s, tenant_id, run, api)
        try:
            with gate.opened(s, "cloud_load", tenant_id, target_id=run.dest_system_id, subject=str(run.id),
                             source=source, approval=approval, starter=starter, content_sha256=sha) as conn:
                got = m.load(conn, api)
        except SAPConnectorError as e:
            raise LoadRefused(502, f"Target system: {e}"[:300]) from e
        ledger.store(s, tenant_id, run.id, self.name, got["records"], payload_sha256=sha, job_id=job_id)
        s.commit()
        return {"status": "completed", "sets": got["sets"], "records": got["records"][:RECORD_CAP],
                "records_truncated": len(got["records"]) > RECORD_CAP}

    def read_back(self, s: Any, tenant_id: str, run_id: Any, records: dict) -> dict:
        from sap.base import SAPConnectorError
        run, target, _ = self._context(s, tenant_id, run_id)
        loaded = ledger.loaded(s, tenant_id, run_id, self.name)
        conn = None
        try:
            conn = self._read_only(s, tenant_id, run, target)
            res = dict(self.module().reconcile(conn, records, loaded))
        except SAPConnectorError as e:
            raise LoadRefused(502, f"Target system: {e}"[:300]) from e
        finally:
            if conn is not None:
                conn.close()
        ledger.store(s, tenant_id, run_id, self.name, res.get("updates") or [])
        return res

    def reconcile(self, s: Any, tenant_id: str, run_id: Any, sent: Optional[dict], by: Optional[str]) -> dict:
        return self.reconcile_run(s, tenant_id, run_id, sent, by)

    def files(self, s: Any, tenant_id: str, run_id: Any, records: dict, entity_code: Optional[str]
              ) -> tuple[str, bytes, str, dict]:
        raise NotImplementedError


class Ariba(_CloudLayouts):
    """SAP Ariba Supplier Management: qualification and preferred rows through the Supplier Data API, the rest as
    import files in SAP's order (sap/ariba_load.py)."""

    name = "ariba"
    label = "SAP Ariba"
    system_types = ("ariba",)
    layout_hash = "layouts:ariba-slp-2611"
    dry_label = "ariba records: "
    reconcile_source = "ariba_api"
    target_map = Delegated("sap.ariba_load.plan", "targets/ariba_supplier.yaml and SAP's import order")
    undo = NotApplicable("An Ariba load has no undo in Meridian: SAP documents no reversal of a supplier "
                         "qualification or preferred-supplier update through the API Meridian calls.")

    def module(self) -> Any:
        from sap import ariba_load
        return ariba_load

    def _checks(self, s: Any, tenant_id: str, run: Any, rules: list[dict], records: dict) -> dict:
        from sap.cloud_layouts import dry_run
        m = self.module()
        out = dry_run(m.LAYOUTS, rules, records)
        plan = m.plan(records)
        out.update(order=plan["steps"], warnings=plan["warnings"], route_conflicts=[])
        return out

    def files(self, s: Any, tenant_id: str, run_id: Any, records: dict, entity_code: Optional[str]
              ) -> tuple[str, bytes, str, dict]:
        data, plan = self.module().package(records)
        return f"ariba_imports_{run_id}.zip", data, "application/zip", {"steps": len(plan["steps"])}


def _claims(s: Any, tenant_id: str, system_id: str) -> dict[str, str]:
    return {r[0]: r[1] for r in s.execute(text(
        "SELECT user_key, route FROM concur_user_routes WHERE tenant_id = CAST(:t AS uuid) "
        "AND system_id = CAST(:s AS uuid)"), {"t": str(tenant_id), "s": system_id}).fetchall()}


def claim(s: Any, tenant_id: str, system_id: str, run_id: Any, keys: set[str], route: str) -> None:
    """Claim Concur users for one route (UPS or the employee file); SAP states the two must not be mixed for the same
    users (docs/load/gaps.md R13). The first route to claim a user keeps it."""
    if keys:
        s.execute(text("INSERT INTO concur_user_routes (tenant_id, system_id, user_key, route, run_id) "
                       "VALUES (CAST(:t AS uuid), CAST(:s AS uuid), :k, :r, CAST(:run AS uuid)) "
                       "ON CONFLICT (tenant_id, system_id, user_key) DO NOTHING"),
                  [{"t": str(tenant_id), "s": system_id, "k": k, "r": route, "run": str(run_id)} for k in sorted(keys)])


class Concur(_CloudLayouts):
    """SAP Concur: users through the User Provisioning Service v4 and list items through List Item Bulk v4; the
    305/350 employee file by import (sap/concur_load.py)."""

    name = "concur"
    label = "SAP Concur"
    system_types = ("concur",)
    layout_hash = "layouts:concur-ups4-lib4-emp2021"
    dry_label = "concur records: "
    reconcile_source = "concur_api"
    target_map = NO_TARGET_MAP
    undo = NotApplicable("A Concur load has no undo in Meridian: SAP documents no reversal of a provisioned user or "
                         "a bulk list-item change through the APIs Meridian calls.")

    def module(self) -> Any:
        from sap import concur_load
        return concur_load

    def _checks(self, s: Any, tenant_id: str, run: Any, rules: list[dict], records: dict) -> dict:
        out = self.module().dry_run(rules, records, _claims(s, tenant_id, str(run.dest_system_id)))
        out["order"] = []
        return dict(out)

    def before_send(self, s: Any, tenant_id: str, run: Any, api: dict) -> None:
        claim(s, tenant_id, str(run.dest_system_id), run.id, self.module().user_keys(api)["ups"], "ups")
        s.commit()  # the claim stands before anything is sent

    def files(self, s: Any, tenant_id: str, run_id: Any, records: dict, entity_code: Optional[str]
              ) -> tuple[str, bytes, str, dict]:
        run = run_row(s, tenant_id, run_id)
        m = self.module()
        if not entity_code:
            raise LoadRefused(422, "Give the Concur entity code the employee file is named after.")
        if not records.get("Employee305") and not records.get("Travel350"):
            raise LoadRefused(422, "No 305 or 350 record to write.")
        claim(s, tenant_id, str(run.dest_system_id), run_id, m.user_keys(records)["flat_file"], "flat_file")
        s.commit()
        name, data = m.employee_file(records, entity_code)
        return name, data, "text/csv", {"employees": len(records.get("Employee305") or [])}


class Fieldglass(_RunLoad):
    """SAP Fieldglass upload connectors: one CSV per connector in load order, read back through the download
    connectors (sap/fieldglass.py). Each record of an uploaded file is a ledger row with the file's sha256."""

    name = "fieldglass"
    label = "SAP Fieldglass"
    system_types = ("fieldglass",)
    gate_kind = "fieldglass_upload"
    audit_action = "fieldglass_upload"
    dry_label = "Fieldglass records: "
    reconcile_source = "fieldglass"
    rules_source = "fieldglass"
    rules = Delegated("api.routes.fieldglass_load.fieldglass_target_rules",
                      "POST /api/v1/systems/{id}/fieldglass/target-rules, from the connector library and settings")
    target_map = NO_TARGET_MAP
    undo = NotApplicable("A Fieldglass upload has no undo in Meridian: a record added is closed, and one updated put "
                         "back, by another upload with modification type D or U (sap/fieldglass.py NO_UNDO).")

    def _context(self, s: Any, tenant_id: str, run_id: Any) -> tuple[Any, dict, list[dict], Optional[str]]:
        from sap import fieldglass as fg
        run = run_row(s, tenant_id, run_id)
        if system_row(s, run.dest_system_id).get("system_type") != self.name:
            raise LoadRefused(422, "The run's target is not an SAP Fieldglass system.")
        stored = fg_stored(s.execute(FG_CONNECTORS_SQL, {"t": str(tenant_id), "s": str(run.dest_system_id)}))
        got = _rules_of(s, tenant_id, str(run.dest_system_id))
        if not got["rules"]:
            raise LoadRefused(409, "The target has no target rules yet: generate them first.")
        stale = None if got["metadata_hash"] == fg.catalogue_hash(stored) else (
            "the rules were generated before the connector settings changed: generate them again")
        return run, fg.catalogue(stored), got["rules"], stale

    def _dry(self, cat: dict, rules: list[dict], records: dict, stale: Optional[str]) -> dict:
        from sap import fieldglass as fg
        out = fg.dry_run(cat, rules, records)
        out["records"] = {k: dict(list(v.items())[:RECORD_CAP]) for k, v in out["records"].items()}
        out["records_sha256"] = self.hash(records)
        out["order"] = fg.order(list(records))
        if stale:
            out["stale"], out["ok"] = stale, False
        return dict(out)

    def dry_run(self, s: Any, tenant_id: str, run_id: Any, records: dict) -> dict:
        _, cat, rules, stale = self._context(s, tenant_id, run_id)
        return self._dry(cat, rules, records, stale)

    def approval_record(self, out: dict, prev: Optional[dict], by: Optional[str]) -> dict:
        rec = super().approval_record(out, None, by)  # a Fieldglass dry run always names its own time
        return rec

    def send(self, s: Any, tenant_id: str, run: Any, source: dict, records: dict, options: dict,
             starter: Optional[str], sha: str, job_id: Optional[str]) -> dict:
        """One file per connector in load order; a file refused or without an answer stops the ones after it (a
        later connector may depend on it)."""
        from api.services import live_write_gate as gate
        from sap import fieldglass as fg
        from sap.base import SAPConnectorError
        _, cat, rules, stale = self._context(s, tenant_id, run.id)
        objs = fg.order(list(records))
        refused = [w for o in objs if (w := fg.upload_refusal(cat["sets"][o]))] if all(
            o in cat["sets"] for o in records) else ["an object is not a Fieldglass connector Meridian loads"]
        if refused:
            raise LoadRefused(409, "; ".join(refused)[:500])
        dry = self._dry(cat, rules, records, stale)
        if not dry["ok"]:
            return {"status": "refused", "reason": "The dry run found errors: nothing was sent.", "dry_run": dry}
        out: list[dict] = []
        try:
            with gate.opened(s, "fieldglass_upload", tenant_id, target_id=run.dest_system_id, subject=str(run.id),
                             source=source, approval=gate.load_approval(s, tenant_id, run.id, sha), starter=starter,
                             content_sha256=sha) as conn:
                for o in objs:
                    data = fg.write_file(cat["sets"][o], records[o])
                    got = fg.upload(conn, cat["sets"][o], data)
                    out.append({"object": o, "records": len(records[o]),
                                "file_sha256": hashlib.sha256(data).hexdigest(), **got})
                    if got["status"] != "received":
                        break
        except SAPConnectorError as e:
            raise LoadRefused(502, f"Target system: {e}"[:300]) from e
        rows = [{"object": u["object"], "key": fg.record_key(cat["sets"][u["object"]], r, i),
                 "op": fg.op_of(cat["sets"][u["object"]], r), "status": u["status"], "http_code": u["http_code"],
                 "message": u["message"], "file_sha256": u["file_sha256"]}
                for u in out for i, r in enumerate(records[u["object"]])]
        ledger.store(s, tenant_id, run.id, self.name, rows, payload_sha256=sha, job_id=job_id)
        s.commit()
        at = ledger.now_iso()
        return {"status": "completed" if all(u["status"] == "received" for u in out) and len(out) == len(objs)
                else "stopped", "uploads": [{**u, "uploaded_at": at} for u in out]}

    def read_back(self, s: Any, tenant_id: str, run_id: Any, records: dict) -> dict:
        from sap import fieldglass as fg
        from sap.base import SAPConnectorError
        run, cat, _, _ = self._context(s, tenant_id, run_id)
        sent = ledger.file_status(s, tenant_id, run_id, self.name)
        conn = None
        try:
            conn = self._read_only(s, tenant_id, run, system_row(s, run.dest_system_id))
            return dict(fg.reconcile(conn, cat, records, sent))
        except SAPConnectorError as e:
            raise LoadRefused(502, f"Target system: {e}"[:300]) from e
        finally:
            if conn is not None:
                conn.close()

    def reconcile(self, s: Any, tenant_id: str, run_id: Any, sent: Optional[dict], by: Optional[str]) -> dict:
        return self.reconcile_run(s, tenant_id, run_id, sent, by)


# ── the registry ─────────────────────────────────────────────────────────────────────────────────────────────────

# Order matters only for rules_for: the first destination of a system type that generates rules owns them.
REGISTRY: dict[str, Destination] = {d.name: d for d in (
    SuccessFactors(), CockpitStaging(), BapiWriteback(), EwmFile(), S4HanaCloud(), Btp(), Ariba(), Concur(),
    Fieldglass())}


def get(name: str) -> Destination:
    """The destination named ``name``; LoadRefused 404 for a name the registry does not hold."""
    try:
        return REGISTRY[name]
    except KeyError:
        raise LoadRefused(404, f"No load destination named {name!r}.") from None


def for_system(system_type: Optional[str]) -> list[Destination]:
    """Every destination that writes to (or files for) a system of ``system_type``."""
    return [d for d in REGISTRY.values() if system_type in d.system_types]


def run_destination(system_type: Optional[str]) -> Optional[Destination]:
    """The destination a migration run's own target-shaped records load into through the route family: the one of
    its target's system type whose dry run and load are implemented here (S/4HANA Cloud, BTP, Ariba, Concur,
    Fieldglass). The staging load runs here too, on the payload of its own dry run (api/routes/staging_load.py)."""
    return next((d for d in for_system(system_type) if d.implements("load") and d.implements("dry_run")), None)


def rules_for(system_type: Optional[str]) -> Destination:
    """The destination whose catalogue generates a system's target rules; a system type no destination names is
    SuccessFactors' (the default of POST /systems/{id}/target-rules before the registry)."""
    return next((d for d in for_system(system_type) if d.rules_source), REGISTRY["successfactors"])


def check_run_id(run_id: Any) -> str:
    try:
        return str(uuid.UUID(str(run_id)))
    except ValueError:
        raise LoadRefused(404, "Run not found.") from None
