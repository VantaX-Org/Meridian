"""One check for the pure helpers of the EWM flash task."""
from datetime import date, datetime
from pathlib import Path
from zoneinfo import ZoneInfo

from workers.tasks import ewm_flash as f


def test_helpers(tmp_path, monkeypatch):
    # 00:10 SAST on the 15th reports the 14th
    assert f.yesterday_sast(datetime(2026, 12, 15, 0, 10, tzinfo=ZoneInfo("Africa/Johannesburg"))) == date(2026, 12, 14)
    assert f.long_date(date(2026, 12, 14)) == "Monday 14 December 2026"

    r = tmp_path / "r.txt"
    r.write_text("# c\na@x.com\n\nB@x.com  # note\n")
    monkeypatch.delenv("EWM_FLASH_RECIPIENTS", raising=False)
    assert f.read_recipients(r, "b@x.com") == ["a@x.com", "B@x.com"]
    assert f.read_recipients(r, "s@x.com")[-1] == "s@x.com"

    k = lambda t, s: {"Warehouse": "4000", "WarehouseTask": t, "WarehouseTaskItem": "1", "WarehouseTaskStatus": s}
    kept = f.keep_open_or_closed([k("1", "C"), k("2", ""), k("3", "")], [k("3", "")])
    assert [x["WarehouseTask"] for x in kept] == ["1", "3"]

    d = tmp_path / "data"
    for n in ("2026-12-10", "2026-12-11", "2026-12-12", "2026-12-13"):
        (d / n).mkdir(parents=True)
        (d / n / "kpi.json").write_text("{}")
    assert f.prior_snapshot(d, date(2026, 12, 13)).name == "2026-12-12"
    f.prune(d)
    assert sorted(p.name for p in d.iterdir()) == ["2026-12-11", "2026-12-12", "2026-12-13"]


def test_flash_is_not_shipped_and_needs_its_settings(monkeypatch):
    root = Path(__file__).resolve().parents[1]
    for name in ("Dockerfile.worker.prod", "Dockerfile.api.prod"):
        assert "rm -rf workers/ewm_flash workers/tasks/ewm_flash.py" in (root / "docker" / name).read_text()
    ignore = (root / ".dockerignore").read_text()
    assert "workers/ewm_flash" in ignore and "workers/tasks/ewm_flash.py" in ignore
    for var in ("EWM_FLASH_SENDER_NAME", "EWM_FLASH_PROFILE_FILE"):
        monkeypatch.delenv(var, raising=False)
    import pytest
    with pytest.raises(f.FlashError, match="EWM_FLASH_SENDER_NAME"):
        f.need_env("EWM_FLASH_SENDER_NAME")
    with pytest.raises(f.FlashError, match="EWM_FLASH_PROFILE_FILE"):
        f.profile()
