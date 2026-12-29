import pandas as pd

from workers import dataset


class _Frames:
    def __init__(self, frames):
        self.frames = frames

    def frame_for(self, cols, grain=None):
        return None


def test_a_bundle_reads_only_the_anchor_and_its_one_to_one_tables(monkeypatch):
    from checks.frames import _graph

    edges, anchors = _graph()
    anchor = anchors["material_master"]
    calls = []

    def fake_load(path, d, modules, tables=None, **kw):
        calls.append(tables)
        return _Frames({anchor: pd.DataFrame({f"{anchor}.MATNR": ["1"]})}), None, 1, 1

    monkeypatch.setattr(dataset, "load_dataset", fake_load)
    dataset.load_module_frame("staging/t/v/", "material_master")
    assert calls[0] is not None and anchor in calls[0]
    assert "MARD" not in calls[0] and "MARC" not in calls[0]  # 1:n tables are never decoded


def test_a_flat_upload_is_loaded_unrestricted(monkeypatch):
    calls = []

    def fake_load(path, d, modules, tables=None, **kw):
        calls.append(tables)
        return _Frames({}), pd.DataFrame({"a": [1]}), 1, 1

    monkeypatch.setattr(dataset, "load_dataset", fake_load)
    assert len(dataset.load_module_frame("uploads/x.parquet", "material_master")) == 1
    assert calls == [None]
