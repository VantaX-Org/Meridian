"""The memory guard reads the container's cgroup limit (v2, then v1) and takes the smaller of it and the host."""

from __future__ import annotations

import pytest

from sap import rfc

GB = 1024 ** 3


@pytest.fixture
def cgroup(tmp_path, monkeypatch):
    v2 = (tmp_path / "memory.max", tmp_path / "memory.current")
    v1 = (tmp_path / "memory.limit_in_bytes", tmp_path / "memory.usage_in_bytes")
    monkeypatch.setattr(rfc, "_CGROUP_FILES", ((str(v2[0]), str(v2[1])), (str(v1[0]), str(v1[1]))))
    monkeypatch.setattr(rfc, "_host_available_bytes", lambda: 25 * GB)
    return v2, v1


def test_cgroup_v2_limit_wins_over_host(cgroup):
    (limit, usage), _ = cgroup
    limit.write_text(f"{8 * GB}\n")
    usage.write_text(f"{3 * GB}\n")
    assert rfc._cgroup_available_bytes() == 5 * GB
    assert rfc.available_memory_bytes() == 5 * GB      # host says 25 GB, the container only has 5 left


def test_v2_max_means_no_limit_and_falls_back_to_v1(cgroup):
    (v2_limit, _), (v1_limit, v1_usage) = cgroup
    v2_limit.write_text("max\n")
    assert rfc._cgroup_available_bytes() is None
    assert rfc.available_memory_bytes() == 25 * GB
    v1_limit.write_text(f"{12 * GB}")
    v1_usage.write_text(f"{2 * GB}")
    assert rfc.available_memory_bytes() == 10 * GB


def test_host_smaller_than_cgroup_headroom(cgroup, monkeypatch):
    (limit, usage), _ = cgroup
    limit.write_text(f"{64 * GB}")
    usage.write_text("0")
    monkeypatch.setattr(rfc, "_host_available_bytes", lambda: 4 * GB)
    assert rfc.available_memory_bytes() == 4 * GB


def test_usage_over_limit_floors_at_zero_and_nothing_known_is_none(cgroup, monkeypatch):
    (limit, usage), _ = cgroup
    limit.write_text(f"{1 * GB}")
    usage.write_text(f"{2 * GB}")
    assert rfc.available_memory_bytes() == 0
    limit.unlink()
    monkeypatch.setattr(rfc, "_host_available_bytes", lambda: None)
    assert rfc.available_memory_bytes() is None
