"""What is changed before an evidence table is stored (docs/phase2/W3-process-spec.md section 5.3).

``EvidenceStore.prepare`` is called by ``workers/tasks/run_extraction`` for an extraction with purpose
``process_evidence``, before the suppression filter and the upload, on a whole frame or on each page:

1. Derived key column. CDHDR and CDPOS rows of a class of ``sap.change_documents.CLASS_TABLES`` get one column per class
   key field (``CDHDR.MATNR``, ``CDHDR.KUNNR``, ``CDHDR.LIFNR``, likewise for CDPOS) holding the stripped OBJECTID on the
   rows of that class and blank on the others. Meridian adds it; it is never requested from SAP. The suppression filter
   and the erasure scan match by column name, so they now find an erased record's change documents.
2. Value masking. CDPOS.VALUE_OLD and VALUE_NEW become ``checks.base.MASKED`` where the field is sensitive
   (``checks.profiling.is_sensitive``), and everywhere when MERIDIAN_EVIDENCE_VALUES is ``off``. Per page, so a sensitive
   value is never written.
3. Limits. CDPOS stops at MERIDIAN_EVIDENCE_MAX_CDPOS_ROWS (coverage ``partial``); a table whose rows x columns exceeds
   WIDE_READ_CELLS is not stored (coverage ``not_read``).

The coverage verdict goes on the extraction's coverage entry under ``evidence`` ({status, reason, rows}); the build task
folds it into ``process_evidence_runs.coverage``.
"""
from __future__ import annotations

from typing import Any, Iterator, Optional

KEY_TABLES = ("CDHDR", "CDPOS")


class EvidenceStore:
    def __init__(self, tenant_id: str, dictionary: Any, *, values_mode: Optional[str] = None,
                 cdpos_cap: Optional[int] = None, cells_limit: Optional[int] = None):
        from api.config import settings
        from sap.extraction_plan import WIDE_READ_CELLS

        self.tenant_id = tenant_id
        self.dictionary = dictionary
        self.values_mode = values_mode or settings.evidence_values
        self.cdpos_cap = int(settings.evidence_max_cdpos_rows if cdpos_cap is None else cdpos_cap)
        self.cells_limit = int(WIDE_READ_CELLS if cells_limit is None else cells_limit)
        self._sensitive: dict[tuple[str, str], bool] = {}
        self.verdicts: dict[str, dict] = {}

    # ---- the three changes ----------------------------------------------------------------------------------

    def is_sensitive(self, tabname: str, fname: str) -> bool:
        key = (tabname, fname)
        if key not in self._sensitive:
            from checks.profiling import is_sensitive

            f = self.dictionary.field(tabname, fname) if self.dictionary is not None else None
            self._sensitive[key] = bool(is_sensitive(tabname, fname, getattr(f, "data_element", None)))
        return self._sensitive[key]

    def add_key_columns(self, table: str, df):
        """The derived key columns (see module docstring). A frame without OBJECTCLAS or OBJECTID is left alone."""
        from sap.change_documents import CLASS_TABLES

        cls_col, id_col = f"{table}.OBJECTCLAS", f"{table}.OBJECTID"
        if table not in KEY_TABLES or cls_col not in df.columns or id_col not in df.columns:
            return df
        cls = df[cls_col].astype("string").str.strip()
        oid = df[id_col].astype("string").str.strip()
        df = df.copy()
        for name, (key, _tables) in CLASS_TABLES.items():
            df[f"{table}.{key}"] = oid.where(cls == name, "").fillna("")
        return df

    def mask_values(self, df):
        """VALUE_OLD and VALUE_NEW masked per row where the field is sensitive, everywhere when values are off."""
        from checks.base import MASKED

        cols = [c for c in ("CDPOS.VALUE_OLD", "CDPOS.VALUE_NEW") if c in df.columns]
        if not cols:
            return df
        df = df.copy()
        if self.values_mode == "off":
            df[cols] = MASKED
            return df
        tn, fn = "CDPOS.TABNAME", "CDPOS.FNAME"
        if tn not in df.columns or fn not in df.columns:
            df[cols] = MASKED  # cannot tell which field a value belongs to: store none
            return df
        t = df[tn].astype("string").str.strip().fillna("")
        f = df[fn].astype("string").str.strip().fillna("")
        import pandas as pd

        uniq = pd.DataFrame({"t": t, "f": f}).drop_duplicates()
        pairs = set(zip(uniq["t"].tolist(), uniq["f"].tolist()))
        hot = {p for p in pairs if self.is_sensitive(*p)}
        if hot:
            sel = (t + "\x00" + f).isin({a + "\x00" + b for a, b in hot})
            for c in cols:
                df[c] = df[c].astype("string").mask(sel, MASKED)
        return df

    def transform_frame(self, table: str, df):
        if table == "CDPOS":
            df = self.mask_values(df)
        return self.add_key_columns(table, df)

    # ---- the sink side -----------------------------------------------------------------------------------------

    def refused(self, table: str) -> bool:
        return self.verdicts.get(table, {}).get("status") == "not_read"

    def _refuse(self, table: str, entry: dict, reason: str) -> None:
        self.verdicts[table] = {"status": "not_read", "reason": reason}
        entry.update(status="not_read", evidence=self.verdicts[table])

    def prepare(self, table: str, data: Any, entry: dict):
        """A transformed frame, or a generator of transformed pages. For a table that is refused the frame path returns
        None and the page path yields nothing; ``refused(table)`` then says the table must not be uploaded."""
        if hasattr(data, "memory_usage"):  # one frame
            cols = len(data.columns)
            if len(data) * max(cols, 1) > self.cells_limit:
                self._refuse(table, entry, f"{len(data):,} rows x {cols} columns is above the cell limit.")
                return None
            if table == "CDPOS" and self.cdpos_cap and len(data) > self.cdpos_cap:
                data = data.iloc[:self.cdpos_cap]
                self._partial(table, entry, len(data))
            return self.transform_frame(table, data)
        return self._pages(table, data, entry)

    def _partial(self, table: str, entry: dict, rows: int) -> None:
        self.verdicts[table] = {"status": "partial", "rows": rows,
                                "reason": f"Stopped at the row cap of {self.cdpos_cap:,} (MERIDIAN_EVIDENCE_MAX_CDPOS_ROWS). "
                                          "Rows are read in object order, so the cap leaves out the last objects of each "
                                          "class, not the oldest dates."}
        entry.update(truncated=True, complete=False, evidence=self.verdicts[table])

    def _pages(self, table: str, pages: Iterator, entry: dict) -> Iterator:
        rows = cells = 0
        capped = False
        for df in pages:
            cells += len(df) * max(len(df.columns), 1)
            if cells > self.cells_limit:
                close = getattr(pages, "close", None)
                if close:
                    close()
                self._refuse(table, entry, f"More than {self.cells_limit:,} cells (rows x columns); the table is not stored.")
                return
            if table == "CDPOS" and self.cdpos_cap:
                room = self.cdpos_cap - rows
                if room <= 0:
                    df, capped = df.iloc[:0], True
                elif len(df) > room:
                    df, capped = df.iloc[:room], True
            if capped and len(df) == 0:
                break
            rows += len(df)
            yield self.transform_frame(table, df)
            if capped:
                break
        if capped:
            close = getattr(pages, "close", None)
            if close:
                close()
            entry.update(status="live", rows=rows)
            self._partial(table, entry, rows)
