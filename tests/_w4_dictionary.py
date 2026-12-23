"""Shared by the Wave 4 spine tests: tables and fields of the ECC dictionary (never invent a field)."""
import json
from functools import lru_cache
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
TABLES = ROOT / "sap/dictionaries/ecc6/tables"
MIGRATION = ROOT / "sap/dictionaries/migration"


@lru_cache(maxsize=None)
def fields(table: str) -> frozenset[str] | None:
    """Field names of a dictionary table, or None when the table is not in the dictionary."""
    p = TABLES / f"{table}.json"
    return frozenset(f["name"] for f in json.loads(p.read_text())["fields"]) if p.exists() else None
