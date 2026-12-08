"""Every failing record key of a rule, past the 100,000 kept in finding_records.

checks/base.py caps failing_record_keys at MAX_FAILING_KEYS so the database and the UI stay pageable. When a rule
fails more records than that, the run writes the full key set to the object store, one parquet file per run and
rule: ``failing-keys/<tenant>/<version>/<check_id>.parquet`` with a single ``record_key`` column. Workbook exports
and record counts read it from there. Purge removes the version's prefix, retention the tenant's, and a data-subject
erasure rewrites each file without the subject's keys."""
from __future__ import annotations

import io
from typing import Iterable, Optional
from urllib.parse import quote

from api.config import settings
from api.services import storage

ROOT = "failing-keys"


def prefix(tenant_id: str, version_id: str) -> str:
    return f"{ROOT}/{tenant_id}/{version_id}/"


def object_name(tenant_id: str, version_id: str, check_id: str) -> str:
    return prefix(tenant_id, version_id) + quote(str(check_id), safe="") + ".parquet"


def write(tenant_id: str, version_id: str, check_id: str, keys: Iterable[str]) -> str:
    """Store the full key set; returns the object name. Idempotent: a rerun overwrites the same object."""
    import pyarrow as pa
    import pyarrow.parquet as pq

    buf = io.BytesIO()
    pq.write_table(pa.table({"record_key": pa.array([str(k) for k in keys], pa.string())}), buf)
    name = object_name(tenant_id, version_id, check_id)
    # suppress=False: suppression filters on field columns; erased keys are removed by the subject-request scan
    storage.upload_file(settings.minio_bucket_uploads, name, buf.getvalue(), suppress=False)
    return name


def read(tenant_id: str, version_id: str, check_id: str) -> Optional[list[str]]:
    """The full key set, or None when the rule stayed under the cap (no file) or storage cannot be read."""
    import pyarrow.parquet as pq

    name = object_name(tenant_id, version_id, check_id)
    try:
        data = storage.download_file(settings.minio_bucket_uploads, name)
    except Exception:
        return None
    return [str(k) for k in pq.read_table(io.BytesIO(data), columns=["record_key"]).column(0).to_pylist()]


def page_past_stored(tenant_id: str, version_id: str, check_id: str, stored: int, offset: int, limit: int,
                     shown: int) -> list[str]:
    """Keys for a page that runs past the ``stored`` rows of finding_records. finding_records holds the first
    ``stored`` keys of the full set, so global position i >= stored is key i of the file.
    ponytail: reads the whole file per page; cache it if deep paging over millions gets used."""
    want = limit - shown
    if want <= 0:
        return []
    keys = read(tenant_id, version_id, check_id) or []
    start = max(offset, stored)
    return keys[start:start + want]
