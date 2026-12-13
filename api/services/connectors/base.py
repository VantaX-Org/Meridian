"""Read-only source connector interface for non-SAP estates (files, object storage, SQL databases).

SAP systems keep their own abstractions in sap/ (SAPConnector, CloudSAPConnector); this one is for everything else
and returns the same thing they do, a pandas DataFrame. Every connector is read only: ``write`` refuses while
``settings.live_writeback_enabled`` (MERIDIAN_LIVE_WRITEBACK_ENABLED) is off, and no connector here implements a
write even when it is on.
"""

from __future__ import annotations

from abc import ABC, abstractmethod
from typing import Any, Iterator

import pandas as pd

from api.services.crypto import decrypt_api_key


class ConnectorError(Exception):
    """Connector failure. Messages never carry secrets."""


class WritebackDisabled(ConnectorError):
    """A write was attempted while live write-back is off."""


def resolve_secret(cfg: dict[str, Any], key: str, jwt_secret: str) -> str:
    """A secret from a connector config: ``<key>_enc`` decrypted with the tenant secret (api/services/crypto.py),
    else a plain ``<key>`` (tests, local drops with no credentials). Empty when neither is set."""
    enc = cfg.get(f"{key}_enc")
    if enc:
        out = decrypt_api_key(enc, jwt_secret)
        if not out:
            raise ConnectorError(f"Could not decrypt {key}.")
        return out
    return str(cfg.get(key) or "")


class SourceConnector(ABC):
    kind = ""

    @abstractmethod
    def ping(self) -> bool:
        """True when the source answers. Never raises."""

    @abstractmethod
    def list_objects(self) -> list[str]:
        """Names readable through ``read`` (files, tables)."""

    @abstractmethod
    def read(self, name: str, limit: int = 0, offset: int = 0) -> pd.DataFrame:
        """One page of ``name`` as a DataFrame; ``limit`` 0 means all rows from ``offset``."""

    def pages(self, name: str, page_size: int = 50_000) -> Iterator[pd.DataFrame]:
        """Every row of ``name`` in pages of ``page_size``."""
        offset = 0
        while True:
            df = self.read(name, page_size, offset)
            if df.empty:
                return
            yield df
            if len(df) < page_size:
                return
            offset += page_size

    def infer_schema(self, name: str, sample: int = 1000) -> dict[str, str]:
        """Column -> type (string, integer, float, boolean, datetime) from the first ``sample`` rows."""
        return infer_schema(self.read(name, sample))

    def write(self, *_: Any, **__: Any) -> None:
        """Refused while live write-back is off; no connector here implements a write."""
        from api.config import settings

        if not settings.live_writeback_enabled:
            raise WritebackDisabled("Live write-back is off on this server; this connector is read only.")
        raise NotImplementedError(f"The {self.kind} connector is read only.")

    def close(self) -> None:
        return None

    def __enter__(self) -> "SourceConnector":
        return self

    def __exit__(self, *_: Any) -> None:
        self.close()


def infer_schema(df: pd.DataFrame) -> dict[str, str]:
    out: dict[str, str] = {}
    for col in df.columns:
        s = df[col].dropna()
        k = pd.api.types.infer_dtype(s, skipna=True) if len(s) else "empty"
        out[str(col)] = {"integer": "integer", "floating": "float", "mixed-integer-float": "float",
                         "decimal": "float", "boolean": "boolean", "datetime64": "datetime",
                         "datetime": "datetime", "date": "datetime"}.get(k, "string")
    return out


def map_to_object(columns: list[str], table: str, overrides: dict[str, str] | None = None) -> dict[str, Any]:
    """Map source columns onto the fields of a Meridian object definition (sap/data_dictionary.py ``table``).

    A column maps to the field of the same name (case-insensitive) or by ``overrides`` {column: field}. Reports the
    unmapped columns, the mandatory and key fields the source does not supply, and refuses an unknown table."""
    from sap.data_dictionary import get_mandatory_fields, get_table_metadata, get_key_fields

    meta = get_table_metadata(table.upper())
    if meta is None:
        raise ConnectorError(f"Unknown object definition {table}.")
    by_upper = {f.upper(): f for f in meta}
    mapping: dict[str, str] = {}
    for c in columns:
        tgt = (overrides or {}).get(c) or by_upper.get(c.strip().upper())
        if tgt and tgt in meta:
            mapping[c] = tgt
    got = set(mapping.values())
    return {"table": table.upper(), "mapping": mapping,
            "unmapped_columns": [c for c in columns if c not in mapping],
            "missing_mandatory": [f for f in get_mandatory_fields(table.upper()) if f not in got],
            "missing_keys": [f for f in get_key_fields(table.upper()) if f not in got]}
