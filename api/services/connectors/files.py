"""File-drop connector: CSV/TSV, Excel, Parquet, JSON and NDJSON from a local directory or S3-compatible storage.

``root`` is a directory path, or ``s3://bucket/prefix`` with ``endpoint`` (host:port), ``access_key`` and
``secret_key`` (or ``secret_key_enc``), ``secure``. S3 access is via the minio client, GET and LIST only.
"""

from __future__ import annotations

import io
import os
from pathlib import Path
from typing import Any

import pandas as pd

from .base import ConnectorError, SourceConnector, resolve_secret

EXTS = (".csv", ".tsv", ".txt", ".xlsx", ".xls", ".parquet", ".json", ".ndjson", ".jsonl")


def parse_bytes(name: str, data: bytes) -> pd.DataFrame:
    ext = os.path.splitext(name.lower())[1]
    buf = io.BytesIO(data)
    try:
        if ext in (".csv", ".txt"):
            return pd.read_csv(buf, sep=None, engine="python", dtype=object, keep_default_na=False)
        if ext == ".tsv":
            return pd.read_csv(buf, sep="\t", dtype=object, keep_default_na=False)
        if ext in (".xlsx", ".xls"):
            return pd.read_excel(buf, dtype=object)
        if ext == ".parquet":
            return pd.read_parquet(buf)
        if ext in (".ndjson", ".jsonl"):
            return pd.read_json(buf, lines=True, dtype=False)
        if ext == ".json":
            return pd.read_json(buf, dtype=False)
    except Exception as e:  # parser errors carry no secrets
        raise ConnectorError(f"Could not parse {name}: {type(e).__name__}") from e
    raise ConnectorError(f"Unsupported file type {ext or name}.")


class FileConnector(SourceConnector):
    kind = "file"

    def __init__(self, cfg: dict[str, Any], jwt_secret: str = "") -> None:
        self.root = str(cfg.get("root") or "")
        if not self.root:
            raise ConnectorError("root is required.")
        self._s3 = None
        if self.root.startswith("s3://"):
            from minio import Minio

            self.bucket, _, self.prefix = self.root[5:].partition("/")
            self._s3 = Minio(cfg.get("endpoint", ""), access_key=cfg.get("access_key", ""),
                             secret_key=resolve_secret(cfg, "secret_key", jwt_secret),
                             secure=bool(cfg.get("secure", True)))

    def ping(self) -> bool:
        try:
            if self._s3:
                return bool(self._s3.bucket_exists(self.bucket))
            return Path(self.root).is_dir()
        except Exception:
            return False

    def list_objects(self) -> list[str]:
        if self._s3:
            objs = self._s3.list_objects(self.bucket, prefix=self.prefix, recursive=True)
            return sorted(o.object_name for o in objs if o.object_name.lower().endswith(EXTS))
        base = Path(self.root)
        return sorted(str(p.relative_to(base)) for p in base.rglob("*") if p.is_file() and p.suffix.lower() in EXTS)

    def _bytes(self, name: str) -> bytes:
        if self._s3:
            r = self._s3.get_object(self.bucket, name)
            try:
                return r.read()
            finally:
                r.close()
                r.release_conn()
        base = Path(self.root).resolve()
        p = (base / name).resolve()
        if base not in p.parents:  # no path traversal out of the drop directory
            raise ConnectorError("Path is outside the drop directory.")
        return p.read_bytes()

    def read(self, name: str, limit: int = 0, offset: int = 0) -> pd.DataFrame:
        # ponytail: whole file is parsed per page; stream/chunk per format if drops outgrow memory
        df = parse_bytes(name, self._bytes(name))
        df = df.iloc[offset:]
        return df.iloc[:limit] if limit else df
