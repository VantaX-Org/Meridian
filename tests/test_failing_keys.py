"""Full failing-key sets past the 100,000 kept in finding_records: parquet write/read, paging past the stored rows,
and the data-subject scan that rewrites a file without the subject's keys."""
from __future__ import annotations

import pytest

from api.services import failing_keys

T, V = "11111111-1111-1111-1111-111111111111", "22222222-2222-2222-2222-222222222222"


@pytest.fixture
def store(monkeypatch):
    objects: dict[tuple[str, str], bytes] = {}

    def upload(bucket, name, data, suppress=True):
        assert suppress is False
        objects[(bucket, name)] = bytes(data)

    def download(bucket, name):
        return objects[(bucket, name)]

    def list_prefix(bucket, prefix):
        return [(n, len(d)) for (b, n), d in objects.items() if b == bucket and n.startswith(prefix)]

    monkeypatch.setattr("api.services.storage.upload_file", upload)
    monkeypatch.setattr("api.services.storage.download_file", download)
    monkeypatch.setattr("api.services.storage.list_prefix", list_prefix)
    return objects


def test_write_read_round_trip(store):
    keys = [f"MATNR-{i:06d}" for i in range(150_000)]
    name = failing_keys.write(T, V, "MM/plant check", keys)
    assert name == f"failing-keys/{T}/{V}/MM%2Fplant%20check.parquet"
    assert failing_keys.read(T, V, "MM/plant check") == keys
    assert failing_keys.read(T, V, "under-the-cap") is None


def test_page_past_stored_continues_from_the_file(store):
    failing_keys.write(T, V, "c1", [str(i) for i in range(20)])
    # 10 rows in finding_records; a page at offset 8 shows 2 of them, the file supplies the next 3
    assert failing_keys.page_past_stored(T, V, "c1", stored=10, offset=8, limit=5, shown=2) == ["10", "11", "12"]
    assert failing_keys.page_past_stored(T, V, "c1", stored=10, offset=15, limit=5, shown=0) == [str(i) for i in
                                                                                                range(15, 20)]
    assert failing_keys.page_past_stored(T, V, "c1", stored=10, offset=0, limit=5, shown=5) == []


def test_subject_scan_rewrites_without_the_subject(store):
    from api.services.subject_requests import scan_failing_keys

    failing_keys.write(T, V, "c1", ["A", "B", "C"])
    failing_keys.write("33333333-3333-3333-3333-333333333333", V, "c1", ["B"])  # another tenant: untouched
    found = scan_failing_keys(T, ["B", "Z"], rewrite=False, collect=True)
    assert found["rows"] == 1 and found["complete"]
    assert list(found["samples"].values()) == [[{"record_key": "B"}]]
    assert failing_keys.read(T, V, "c1") == ["A", "B", "C"]
    scan_failing_keys(T, ["B"], rewrite=True)
    assert failing_keys.read(T, V, "c1") == ["A", "C"]
    assert failing_keys.read("33333333-3333-3333-3333-333333333333", V, "c1") == ["B"]
