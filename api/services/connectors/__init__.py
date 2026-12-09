"""Read-only connectors for non-SAP sources. See docs/connectors/capability-matrix.md for what is tested against what."""

from __future__ import annotations

from typing import Any

from .base import ConnectorError, SourceConnector, WritebackDisabled, infer_schema, map_to_object
from .files import FileConnector
from .sql import SQLConnector

REGISTRY: dict[str, type[SourceConnector]] = {"file": FileConnector, "sql": SQLConnector}


def open_connector(kind: str, cfg: dict[str, Any], jwt_secret: str = "") -> SourceConnector:
    if kind not in REGISTRY:
        raise ConnectorError(f"Unknown connector {kind}; use one of {sorted(REGISTRY)}.")
    return REGISTRY[kind](cfg, jwt_secret)  # type: ignore[call-arg]


__all__ = ["ConnectorError", "SourceConnector", "WritebackDisabled", "FileConnector", "SQLConnector",
           "open_connector", "infer_schema", "map_to_object", "REGISTRY"]
