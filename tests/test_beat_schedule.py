"""Beat schedule: crontabs are read in the app's zone (SAST), frequent entries expire, the flash entry is opt-in."""
from datetime import datetime, timezone
from zoneinfo import ZoneInfo

from celery.schedules import crontab, maybe_schedule

from workers.scheduler import BEAT_EXPIRES, _compute_next_run, celery_app, schedule_zone

UTC = timezone.utc


def _next_fire(name: str, after: datetime) -> datetime:
    sched = maybe_schedule(celery_app.conf.beat_schedule[name]["schedule"], app=celery_app)
    # beat's clock (app.now) is in the app zone; give the schedule the same, whatever the host TZ is
    local = after.astimezone(ZoneInfo(celery_app.conf.timezone))
    sched.nowfun = lambda: local
    return (local + sched.remaining_estimate(local)).astimezone(UTC)


def test_beat_crontabs_are_sast_not_utc():
    assert celery_app.conf.timezone == "Africa/Johannesburg"
    after = datetime(2026, 12, 29, 10, 0, tzinfo=UTC)
    # crontab(hour=0, minute=0) is 00:00 SAST = 22:00 UTC, not 00:00 UTC
    assert _next_fire("daily-analysis-02am", after) == datetime(2026, 12, 29, 22, 0, tzinfo=UTC)
    # Monday 01:00 SAST = Sunday 23:00 UTC
    assert _next_fire("weekly-cleaning-monday-03am", after) == datetime(2027, 1, 3, 23, 0, tzinfo=UTC)


def test_frequent_entries_expire_after_their_interval():
    after = datetime(2026, 12, 29, 10, 0, tzinfo=UTC)
    for name, entry in celery_app.conf.beat_schedule.items():
        sched = maybe_schedule(entry["schedule"], app=celery_app)
        if not isinstance(sched, crontab):
            continue
        sched.nowfun = lambda: after
        first = after + sched.remaining_estimate(after)
        second_after = first
        sched.nowfun = lambda: second_after
        gap = (second_after + sched.remaining_estimate(second_after) - first).total_seconds()
        if gap <= 900:
            assert entry.get("options", {}).get("expires") == BEAT_EXPIRES[name], name
            assert BEAT_EXPIRES[name] >= gap, name


def test_flash_entry_is_opt_in():
    assert "ewm-flash-daily" not in celery_app.conf.beat_schedule  # EWM_FLASH_ENABLED is unset in tests


def test_schedule_zone_defaults_to_sast(monkeypatch):
    monkeypatch.delenv("MERIDIAN_SCHEDULE_USE_TENANT_TZ", raising=False)
    assert schedule_zone("America/New_York").utcoffset(None).total_seconds() == 7200
    nxt = _compute_next_run("0 2 * * *", "America/New_York")
    assert nxt.utcoffset().total_seconds() == 7200 and nxt.hour == 2
    monkeypatch.setenv("MERIDIAN_SCHEDULE_USE_TENANT_TZ", "1")
    assert _compute_next_run("0 2 * * *", "America/New_York").hour == 2
    assert _compute_next_run("0 2 * * *", "America/New_York").utcoffset().total_seconds() != 7200
    assert schedule_zone("not/a/zone").utcoffset(None).total_seconds() == 7200
