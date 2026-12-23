"""Shared by the lane D Postgres tests (evidence pack, landed, verify, routes): a fake object store, a load file with
a stored copy, and the standing decisions of its records. Needs MERIDIAN_TEST_DB_URL and LLM_KEK is set here."""
from __future__ import annotations

import json
import uuid
from types import SimpleNamespace

import pandas as pd
import pytest
from cryptography.fernet import Fernet
from sqlalchemy import text

from tests.test_ledger_support import PG, owner, q, s, session  # noqa: F401

STORE: dict[str, bytes] = {}
MODULE = "sd_customer_master"


@pytest.fixture(autouse=True)
def store(monkeypatch):
    """An in-memory object store behind api.services.storage, and a key-encryption key for the signing keys."""
    from api.services import storage
    from api.utils import crypto

    STORE.clear()
    monkeypatch.setenv("LLM_KEK", Fernet.generate_key().decode())
    monkeypatch.setattr(crypto, "_encryptor", None)
    monkeypatch.setattr(storage, "upload_file", lambda b, k, d, *a, **kw: STORE.__setitem__(k, d))
    monkeypatch.setattr(storage, "download_file", lambda b, k: STORE[k])
    monkeypatch.setattr(storage, "list_prefix", lambda b, p: [(k, len(v)) for k, v in sorted(STORE.items())
                                                              if k.startswith(p)])
    monkeypatch.setattr(storage, "delete_prefix", lambda b, p: (sum(STORE.pop(k) is not None for k in
                                                                    [k for k in STORE if k.startswith(p)]), 0))
    yield STORE


def frames() -> tuple[dict, dict]:
    """Two target tables: KNA1 (client level, three customers) and KNB1 (two company codes)."""
    kna1 = pd.DataFrame({"KUNNR": ["1000", "1001", "1002"], "NAME1": ["Acme", "Bolt", "Cog"],
                         "SOURCE_RECORD": ["1000", "1001", "1002"]}).astype("string")
    knb1 = pd.DataFrame({"KUNNR": ["1000", "1001", "1002", "1002"], "BUKRS": ["1000", "1000", "1000", "2000"],
                         "AKONT": ["140000"] * 4, "SOURCE_RECORD": ["1000", "1001", "1002", "1002"]}).astype("string")
    held = {"KNA1": pd.DataFrame({"KUNNR": ["1003"], "NAME1": ["Held"], "SOURCE_RECORD": ["1003"]}).astype("string")}
    return {"KNA1": kna1, "KNB1": knb1}, held


def seed_export(owner, s, load=None, held=None, snapshot_copy=True) -> dict:
    """A run of the seeded tenant's ECC system with an export row and, unless told otherwise, its stored copy."""
    from api.services.migration import snapshot

    load, held = (load, held) if load is not None else frames()
    tid, run_id, export_id = s["tid"], str(uuid.uuid4()), str(uuid.uuid4())
    q(owner, tid, "INSERT INTO migration_runs (id, tenant_id, mode, source_system_id, source_version_id, "
                  "target_release, modules, status) VALUES (:r, :t, 'source_to_destination', :sys, :v, 's4hana', "
                  "ARRAY['sd_customer_master'], 'exported')", r=run_id, t=tid, sys=s["ecc"], v=s["run"])
    pre = sha = None
    if snapshot_copy:
        pre, sha = snapshot.write(tid, run_id, export_id, load, held)
    q(owner, tid, "INSERT INTO migration_export_files (id, tenant_id, run_id, export_format, record_count, filename, "
                  "snapshot_prefix, snapshot_sha256) VALUES (:e, :t, :r, 'csv', :n, 'load.zip', :p, :h)",
      e=export_id, t=tid, r=run_id, n=sum(len(d) for d in load.values()), p=pre, h=sha)
    return {"run_id": run_id, "export_id": export_id, "load": load, "held": held}


def approve_fixes(owner, s, keys=("1000", "1001")) -> None:
    """Two approved remediation items; the capture trigger of migration 200 writes their ledger rows."""
    tid, batch = s["tid"], str(uuid.uuid4())
    q(owner, tid, "INSERT INTO remediation_batches (id, tenant_id, name, status) VALUES (:b, :t, 'fixes', 'draft')",
      b=batch, t=tid)
    for k in keys:
        q(owner, tid, "INSERT INTO remediation_items (tenant_id, batch_id, scope, module, check_id, record_key, "
                      "grain, field, current_value, proposed_value) VALUES (:t, :b, :sc, :m, 'CU001', :k, 'KNA1', "
                      "'NAME1', 'old', 'new')", t=tid, b=batch, sc=s["ecc"], m=MODULE, k=k)
    q(owner, tid, "UPDATE remediation_batches SET status = 'approved', approved_by_label = 'Cara Owner', "
                  "approved_at = now() WHERE id = :b", b=batch)


def waive(owner, s, key="1002") -> None:
    from api.services import ledger
    from tests.test_ledger_support import put_ledger

    put_ledger(owner, s["tid"], key=key, decision="waive", scope=s["ecc"], module=MODULE, check_id="CU002",
               source_table="backfill")
    with session(owner, s["tid"]) as ses:
        ledger.rebuild_current(ses, s["tid"])
        ses.commit()


def build_and_seal(owner, s, export_id, actor=None) -> dict:
    from api.services import evidence

    with session(owner, s["tid"]) as ses:
        manifest, atts = evidence.build_handover(ses, s["tid"], export_id)
        pack = evidence.seal(ses, s["tid"], manifest, atts, actor)
        ses.commit()
    return pack


def sql_as_owner(owner, tid, sql, **p):
    """Run ``sql`` with triggers off (session_replication_role = replica): what a database owner could do."""
    with owner.begin() as c:
        c.execute(text("SELECT set_config('app.tenant_id', :t, true)"), {"t": str(tid)})
        c.execute(text("SET LOCAL session_replication_role = replica"))
        c.execute(text(sql), p)


def target_extract(monkeypatch, tables: dict) -> None:
    """Make the reconciliation's target extract these frames (columns ``TABLE.FIELD``)."""
    import workers.dataset as ds

    monkeypatch.setattr(ds, "load_dataset", lambda path, d, *a, **kw: (SimpleNamespace(frames=tables), None, 0, 0))


def seed_reconciliation(owner, s, run_id, tables) -> str:
    rid = str(uuid.uuid4())
    q(owner, s["tid"], "UPDATE analysis_versions SET metadata = metadata || CAST(:m AS jsonb) WHERE id = :v",
      m=json.dumps({"dataset_path": "memory"}), v=s["run"])
    q(owner, s["tid"], "INSERT INTO migration_reconciliations (id, tenant_id, run_id, status, target_version_id, "
                       "tables) VALUES (:i, :t, :r, 'done', :v, CAST(:tb AS jsonb))",
      i=rid, t=s["tid"], r=run_id, v=s["run"],
      tb=json.dumps([{"table": t, "comparable": True, "unexpected": 0, "expected_differences": 0,
                      "real_differences": 0} for t in tables]))
    return rid
