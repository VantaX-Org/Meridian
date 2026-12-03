"""A SuccessFactors entity set of many server pages is written page by page: every row lands in the stored
parquet (one row group a page), checks/frames.ParquetTable reads it, and no more than the current page is
held in memory. Synthetic data; no system is contacted."""
import gc
import io
import weakref

import pandas as pd
import pyarrow.parquet as pq

from api.services import suppression
from api.services.connectivity_manager import ConnectivityManager
from checks.frames import ParquetTable
from workers.tasks.run_extraction import write_chunks

PAGES, ROWS = 40, 1000


class Page(list):
    """A server page; a list subclass so the test can hold a weak reference to it."""


class ManyPagesSF:
    def __init__(self):
        self.refs: list[weakref.ref] = []
        self.most_alive = 0

    def read_entity_set(self, ent, **kw):  # the eager read: never used when pages are available
        raise AssertionError("read whole")

    def iter_entity_set(self, ent, **kw):
        for p in range(PAGES):
            gc.collect()
            self.most_alive = max(self.most_alive, sum(r() is not None for r in self.refs))
            page = Page({"personIdExternal": f"P{p}-{i}", "startDate": "2020-01-01", "__metadata": {"uri": "u"},
                         **({"genericString1": "x"} if p == PAGES - 1 else {})} for i in range(ROWS))
            self.refs.append(weakref.ref(page))
            yield page
            del page


def test_every_page_lands_one_row_group_each_with_one_page_alive(monkeypatch):
    monkeypatch.setattr(suppression, "filter_frame", lambda tenant, df: (df, []))
    monkeypatch.setattr(suppression, "record_dropped", lambda tenant, dropped: None)
    mgr = ConnectivityManager.__new__(ConnectivityManager)
    mgr._sf_edmx = None
    mgr._sf_family = lambda conn, prefix: ["PerGlobalInfoZAF"]
    conn, stored = ManyPagesSF(), {}

    def sink(table, chunks, entry):
        stored[table] = write_chunks("t1", chunks)

    out = mgr._sf_every_entity_set(conn, set(), {}, sink)
    data = stored["PerGlobalInfoZAF"]
    assert out[0]["status"] == "live" and out[0]["rows"] == PAGES * ROWS
    assert len(ParquetTable(data)) == PAGES * ROWS
    df = pd.read_parquet(io.BytesIO(data))
    assert df["PerGlobalInfoZAF.personIdExternal"].nunique() == PAGES * ROWS  # every row, none sampled
    assert df["PerGlobalInfoZAF.genericString1"].notna().sum() == ROWS  # a column only the last page had
    assert "PerGlobalInfoZAF.__metadata" not in df.columns
    assert pq.ParquetFile(io.BytesIO(data)).num_row_groups == PAGES
    assert conn.most_alive <= 1  # each page freed before the next is read
