"""Celery task: the EWM warehouse daily flash (off unless EWM_FLASH_ENABLED=1; not shipped in production images).

Beat fires ``run_daily`` at 00:10 SAST (see workers/scheduler.py; beat crontabs are SAST). It reports on the SAST day that has
just ended. The code is in ``workers/ewm_flash`` and is the same code that ran from a laptop with launchd; this
module is the port of its ``run_daily.sh``:

1. Take the newest earlier snapshot in ``<data>/data/YYYY-MM-DD`` and pull what changed since then from the
   production EWM OData APIs (``delta.sh``, read-only), merging it onto a copy of that snapshot.
2. Pull the open warehouse tasks and keep a task row only if it is closed or still open. Compare the row count with
   the server count and stop when it is more than 0.5 % off.
3. Build the KPI, extension and root-cause files, the work-in-progress file, then the five report files
   (PDF flash, management deck and workbook, findings deck and workbook).
4. Mail the five files to ``EWM_FLASH_RECIPIENTS`` (or an optional ``recipients.txt``) plus the sender with Microsoft Graph. A failure mails the sender only.
5. Keep the last three snapshots (about 500-600 MB each).

State lives under ``EWM_FLASH_DATA_DIR`` (default ``/data/ewm_flash``, the ``flash_data`` volume): ``data/``,
``out/`` and ``logs/``. SAP credentials come from ``SAP_USER`` and ``SAP_PASSWD``; the host from ``EWM_SAP_BASE`` and
the client from ``EWM_SAP_CLIENT``. Customer names, labels and KPI baselines come from the JSON file named by
``EWM_FLASH_PROFILE_FILE`` (see tools/flash_profile.py). Sender name and signature: ``EWM_FLASH_SENDER_NAME``.
None of these has a default; a missing one fails the run with a message.

The first run needs an earlier snapshot. Copy one into ``data/<date>`` on the volume, or set
``EWM_FLASH_BOOTSTRAP_SINCE=YYYY-MM-DD`` to build from an empty snapshot (a slow full pull of that period).

Nothing is written to SAP. Never log the credentials.
"""

from __future__ import annotations

import fcntl
import html
import json
import logging
import os
import re
import shutil
import subprocess
import sys
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Callable, Optional
from zoneinfo import ZoneInfo

from celery.exceptions import SoftTimeLimitExceeded

from workers.celery_app import celery_app

logger = logging.getLogger("meridian.worker.ewm_flash")

CODE_DIR = Path(__file__).resolve().parent.parent / "ewm_flash"
TZ = ZoneInfo("Africa/Johannesburg")
SNAPSHOT_FILES = ("wt", "odoi", "idh", "idi", "pi", "pic")
SERVICE_WT = "sap/API_WAREHOUSE_ORDER_TASK/WarehouseTask"
KEEP_SNAPSHOTS = 3
EXPECTED_REPORTS = 5
MIME = {
    ".pdf": "application/pdf",
    ".pptx": "application/vnd.openxmlformats-officedocument.presentationml.presentation",
    ".xlsx": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
}


class FlashError(RuntimeError):
    """A step failed; the message goes in the FAILED mail."""


def need_env(name: str) -> str:
    v = os.getenv(name, "").strip()
    if not v:
        raise FlashError(f"{name} is not set")
    return v


def profile() -> dict:
    """The customer profile JSON named by EWM_FLASH_PROFILE_FILE (names, labels, baselines)."""
    try:
        return json.loads(Path(need_env("EWM_FLASH_PROFILE_FILE")).read_text(encoding="utf-8"))
    except (OSError, ValueError) as e:
        raise FlashError(f"cannot read EWM_FLASH_PROFILE_FILE: {e}")


def yesterday_sast(now: Optional[datetime] = None) -> date:
    return ((now or datetime.now(TZ)).astimezone(TZ) - timedelta(days=1)).date()


def long_date(d: date) -> str:
    return f"{d:%A} {d.day} {d:%B %Y}"


def read_recipients(path: Path, sender: str) -> list[str]:
    """Non-comment lines of recipients.txt plus the sender, de-duplicated, order kept."""
    env = os.getenv("EWM_FLASH_RECIPIENTS")
    lines = env.replace(";", ",").split(",") if env else (path.read_text().splitlines() if path.exists() else [])
    out: list[str] = []
    for line in lines:
        a = line.split("#", 1)[0].strip()
        if a and a.lower() not in {x.lower() for x in out}:
            out.append(a)
    if sender.lower() not in {x.lower() for x in out}:
        out.append(sender)
    return out


def keep_open_or_closed(rows: list[dict], open_rows: list[dict]) -> list[dict]:
    """Keep a task row if it has a status, or is in the open-task pull (status '' rows that were not re-pulled are stale)."""
    key = lambda r: (r["Warehouse"], r["WarehouseTask"], r["WarehouseTaskItem"])  # noqa: E731
    op = {key(r) for r in open_rows}
    return [r for r in rows if r["WarehouseTaskStatus"] != "" or key(r) in op]


def prior_snapshot(data: Path, day: date) -> Optional[Path]:
    older = sorted(p for p in data.glob("20??-??-??") if p.is_dir() and p.name < day.isoformat() and (p / "kpi.json").exists())
    return older[-1] if older else None


def prune(data: Path, keep: int = KEEP_SNAPSHOTS) -> None:
    for p in sorted(p for p in data.glob("20??-??-??") if p.is_dir())[:-keep]:
        shutil.rmtree(p, ignore_errors=True)


def _run(cmd: list[str], log, env: Optional[dict] = None, fail: str = "step failed") -> str:
    r = subprocess.run(cmd, cwd=CODE_DIR, env=env, capture_output=True, text=True)
    log.write(f"$ {' '.join(cmd[:4])} ... rc={r.returncode}\n{r.stdout[-4000:]}\n{r.stderr[-4000:]}\n")
    log.flush()
    if r.returncode:
        raise FlashError(f"{fail} (exit {r.returncode})")
    return r.stdout


def build(day: date, root: Path, log, step: Callable[[str], None] = lambda _: None) -> list[Path]:
    """Build the five report files for ``day``. Returns their paths."""
    data, X = root / "data", day.isoformat()
    D, O = data / X, root / "out" / X
    py = sys.executable
    env = {**os.environ, "OD_TOP": "5000"}
    if not (D / "kpi.json").exists():
        step("pull")
        P = prior_snapshot(data, day)
        if P is None:
            since = os.getenv("EWM_FLASH_BOOTSTRAP_SINCE")
            if not since:
                raise FlashError(f"no earlier data dir to build on: seed {data}/<date> from a laptop run, or set EWM_FLASH_BOOTSTRAP_SINCE=YYYY-MM-DD")
            P = data / f"{since}-empty"
            P.mkdir(parents=True, exist_ok=True)
            for f in SNAPSHOT_FILES:
                (P / f"{f}.json").write_text("[]")
            since_ts = f"{since}T00:00:00Z"
        else:
            since_ts = f"{P.name}T00:00:00Z"
        D.mkdir(parents=True, exist_ok=True)
        out = _run(["bash", "delta.sh", str(P), str(D), since_ts], log, env, "OData delta pull failed")
        (D / "delta.txt").write_text(out)
        if "FAIL" in out:
            raise FlashError("OData delta pull failed")
        _run([py, "-I", "tools/od.py", "pull", SERVICE_WT, "WarehouseTaskStatus eq ''",
              "Warehouse,WarehouseTask,WarehouseTaskItem", str(D / "inc" / "open.json")], log, env, "open-task pull failed")
        srv = int(_run([py, "-I", "tools/od.py", "count", SERVICE_WT], log, env, "task count failed").strip().split()[-1])
        wt = keep_open_or_closed(json.loads((D / "wt.json").read_text()), json.loads((D / "inc" / "open.json").read_text()))
        (D / "wt.json").write_text(json.dumps(wt))
        if abs(len(wt) - srv) > srv * 0.005:
            raise FlashError(f"row count off: {len(wt)} rows against {srv} on the server")
        (D / "pulltime.txt").write_text(f"{day:%a %d %b %Y} 21:59:59 UTC\n")
        step("kpi")
        _run([py, "tools/kpi.py", str(D), str(D / "kpi.json")], log, env, "KPI build failed")
        _run([py, "tools/ext.py", str(D), str(D / "kpi.json"), str(D / "ext.json")], log, env, "KPI build failed")
        _run([py, "tools/rc.py", str(D), str(D / "kpi.json"), str(D / "rc.json")], log, env, "KPI build failed")
    step("reports")
    O.mkdir(parents=True, exist_ok=True)
    _run([py, "-I", "tools/wip.py", str(D), str(D / "wip.json")], log, env, "WIP build failed")
    _run([py, "tools/pdf.py", str(D / "kpi.json"), str(D / "ext.json"), str(O)], log, env, "PDF build failed")
    _run([py, "tools/build_flash.py", str(D / "kpi.json"), str(O)], log, env, "deck build failed")
    files = sorted(O.glob(f"EWM_{profile()['site']}_*_{X}.*"))
    if len(files) != EXPECTED_REPORTS:
        raise FlashError(f"expected {EXPECTED_REPORTS} report files, found {len(files)}")
    return files


def _client(sender: str):
    from workers.email_backends.microsoft_graph import create_graph_client

    client = create_graph_client()
    if client is None:
        raise FlashError("Microsoft Graph is not configured (MICROSOFT_* and EMAIL_FROM)")
    client.from_email = sender
    return client


def send_report(day: date, files: list[Path], sender: str) -> list[str]:
    to = read_recipients(CODE_DIR / "recipients.txt", sender)
    sender_name = need_env("EWM_FLASH_SENDER_NAME")
    p = profile()
    dl = long_date(day)
    body = (
        "<p>Good morning,</p>"
        f"<p>Attached is the EWM warehouse {p['warehouse']} ({p['site']}) flash for {dl}, read from production at end of day. "
        "Page 1 is a work-in-progress indication and needs business validation. "
        "Putaways are counted at the final bin and picks at the source bin.</p>"
        f"<ul><li>EWM_{p['site']}_Flash: day, week and month in one PDF</li>"
        "<li>Management Flash: deck and workbook, with root cause for this week's moves</li>"
        "<li>Findings Update: each baseline finding against yesterday, deck and workbook</li></ul>"
        f"<p>Regards,<br>{html.escape(sender_name)}</p>"
    )
    atts = [(f.name, f.read_bytes(), MIME.get(f.suffix, "application/octet-stream")) for f in files]
    if not _client(sender).send_email(to, f"EWM {p['site']} warehouse flash - {dl}", body, sender_name=sender_name, attachments=atts):
        raise FlashError("Microsoft Graph refused the mail")
    return to


def notify_failure(day: date, why: str, sender: str) -> None:
    try:
        _client(sender).send_email([sender], f"EWM flash FAILED - {long_date(day)}", f"<p>The EWM PDC flash for {long_date(day)} failed: {why}</p><p>Log: flash_data volume, logs/{day}.log</p>")
    except Exception:  # the log still has the original failure
        logger.exception("could not send the FAILED notice")


@celery_app.task(
    name="workers.tasks.ewm_flash.run_daily",
    bind=True,
    acks_late=False,
    soft_time_limit=4 * 3600,  # a full delta pull plus the build; the celery default is 30 minutes
    time_limit=4 * 3600 + 300,
)
def run_daily(self, report_date: Optional[str] = None, send: bool = True) -> dict:
    """Build and mail the flash. ``report_date`` is YYYY-MM-DD (default: yesterday SAST); ``send=False`` builds only."""
    root = Path(os.getenv("EWM_FLASH_DATA_DIR", "/data/ewm_flash"))
    day = date.fromisoformat(report_date) if report_date else yesterday_sast()
    sender = os.getenv("EWM_FLASH_SENDER") or os.getenv("EMAIL_FROM") or ""
    (root / "logs").mkdir(parents=True, exist_ok=True)
    (root / "data").mkdir(parents=True, exist_ok=True)
    lock = open(root / ".run.lock", "w")
    try:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError:
        logger.warning("ewm_flash already running, skipping %s", day)
        return {"date": str(day), "status": "already_running"}
    try:
        with open(root / "logs" / f"{day}.log", "a") as log:
            log.write(f"--- {datetime.now(TZ):%F %T} run {day}\n")
            try:
                if not sender:
                    raise FlashError("no sender: set EWM_FLASH_SENDER or EMAIL_FROM")
                if send:
                    need_env("EWM_FLASH_SENDER_NAME")
                profile()
                files = build(day, root, log)
                to = send_report(day, files, sender) if send else []
                prune(root / "data")
                log.write(f"done: {len(files)} files, {len(to)} recipients\n")
                return {"date": str(day), "status": "sent" if send else "built", "files": [f.name for f in files], "recipients": len(to)}
            except (FlashError, SoftTimeLimitExceeded, OSError, ValueError) as e:
                why = re.sub(r"\s+", " ", str(e) or type(e).__name__)
                log.write(f"FAILED: {why}\n")
                logger.error("ewm_flash %s failed: %s", day, why)
                if send and sender:
                    notify_failure(day, why, sender)
                return {"date": str(day), "status": "failed", "error": why}
    finally:
        lock.close()
