"""PyRFC connector implementation.

Wraps pyrfc as an optional import so the rest of the codebase never imports
pyrfc directly. If pyrfc is not installed, SAPConnectorError is raised on
connect() — not on import of this module.
"""

from __future__ import annotations

import functools
import heapq
import logging
import hashlib
import multiprocessing
import multiprocessing.util
import os
import queue
import re
import time
from collections import deque
from concurrent.futures import (
    FIRST_COMPLETED, Future, ProcessPoolExecutor, ThreadPoolExecutor, TimeoutError as FutureTimeoutError, wait,
)
from itertools import chain, count
from typing import TYPE_CHECKING, Callable, Optional, Protocol, Iterator

import pandas as pd

from .base import BAPICall, SAPConnectionParams, SAPConnector, SAPConnectorError, rfc_logon_kwargs
from .interface_register import InterfacePolicyError

if TYPE_CHECKING:
    from .odp import ODPReader

logger = logging.getLogger("meridian.sap.rfc")


class _Conn(Protocol):
    """What RFCConnector needs from a pyrfc Connection (or the test fake)."""

    def call(self, function: str, **params) -> dict: ...
    def close(self) -> None: ...


# Table readers. RFC_READ_TABLE returns each row in a 512-byte work area (wider rows are read in column groups and
# joined back on the key). /BODS/RFC_READ_TABLE2 (the Data Services reader, shipped with the SAP BODS/ODP support
# packages) returns rows in a work area of up to 30,000 bytes, named by its OUT_TABLE export, so most tables read in
# one group. BBP_RFC_READ_TABLE (SRM/BBP layer) has RFC_READ_TABLE's interface and work area; Basis teams that refuse
# RFC_READ_TABLE sometimes allow it. All three are read-only. Chosen per connection (SAPConnectionParams.read_function
# or MERIDIAN_RFC_READ_FUNCTION); "auto" probes RFC_FUNCTION_SEARCH in AUTO_ORDER. The DataFrame is the same.
READ_TABLE = "RFC_READ_TABLE"
BODS_READ_TABLE = "/BODS/RFC_READ_TABLE2"
BBP_READ_TABLE = "BBP_RFC_READ_TABLE"
READ_FUNCTIONS: dict[str, int] = {READ_TABLE: 512, BBP_READ_TABLE: 512, BODS_READ_TABLE: 30000}  # work area bytes
AUTO_ORDER = (BODS_READ_TABLE, BBP_READ_TABLE)

PAYROLL_FUNCTION = "Z_MERIDIAN_PAYROLL_TOTALS"
PAYROLL_TABLE = "ZMERIDIAN_PAYRT"
PAYROLL_FIELDS = ["PERNR", "SEQNR", "FPPER", "INPER", "PAYDT", "LGART", "BETRG", "ANZHL", "WAERS"]


# SAP's reply to a locked or expired user. Nothing here should retry on these: every further
# attempt extends SAP's lock, and the operator has to act (SU01) rather than wait.
_LOGON_LOCKED = ("too many failed attempts", "password logon no longer possible",
                 "user is locked", "logon currently not possible")


# Per-system cooldown after a lock/expiry reply. Meridian must not be able to contribute to a
# lock: once SAP says the user is locked or expired, every further attempt is another failed
# attempt, and repeated attempts are what turn a locked user into a stubbornly locked one.
_LOGON_BLOCKED: dict[str, float] = {}
_LOGON_COOLDOWN_S = 15 * 60


def _logon_key(params) -> str:
    return f"{params.host}/{params.sysnr}/{params.client}/{params.user}"


def logon_blocked_for(params) -> float:
    """Seconds still to wait before this system may be connected to again (0 = allowed)."""
    import time
    until = _LOGON_BLOCKED.get(_logon_key(params), 0.0)
    return max(0.0, until - time.time())


def _note_logon_failure(params, message: str) -> None:
    import time
    if any(k in message.lower() for k in _LOGON_LOCKED):
        _LOGON_BLOCKED[_logon_key(params)] = time.time() + _LOGON_COOLDOWN_S


def clear_logon_block(params) -> None:
    """Called by an operator action (a connection test) so a fixed password takes effect at once."""
    _LOGON_BLOCKED.pop(_logon_key(params), None)


class ExtractionMemoryError(RuntimeError):
    """Raised instead of letting the process be OOM-killed.

    An OOM kill is SIGKILL: no `finally`, no `close()`. The RFC sessions are left dangling, and
    SAP counts an uncleaned session against the user exactly as it counts a failed logon - which
    is how the sandbox user was locked twice. Failing cleanly keeps the sessions closable, so the
    account cannot be locked by running out of memory.
    """


def _host_available_bytes() -> int | None:
    """MemAvailable from /proc/meminfo, or None where it cannot be read."""
    try:
        with open("/proc/meminfo", encoding="ascii") as f:
            for line in f:
                if line.startswith("MemAvailable:"):
                    return int(line.split()[1]) * 1024
    except (OSError, ValueError, IndexError):
        return None
    return None


def _read_int(path: str) -> int | None:
    try:
        with open(path, encoding="ascii") as f:
            return int(f.read().strip())
    except (OSError, ValueError):  # missing file, or "max" (no limit)
        return None


# cgroup v2, then v1: (limit, usage). v1 reports "no limit" as a huge number (~2^63), which never wins the min.
_CGROUP_FILES = (("/sys/fs/cgroup/memory.max", "/sys/fs/cgroup/memory.current"),
                 ("/sys/fs/cgroup/memory/memory.limit_in_bytes", "/sys/fs/cgroup/memory/memory.usage_in_bytes"))


def _cgroup_available_bytes() -> int | None:
    """Headroom left under the container's memory limit, or None when no limit is set.

    /proc/meminfo shows the host: a worker capped at 8 GB on a 30 GB box sees ~25 GB "available" and the
    guard lets through a read the kernel then OOM-kills inside the cgroup."""
    for limit_path, usage_path in _CGROUP_FILES:
        limit = _read_int(limit_path)
        if limit is not None:
            return max(0, limit - (_read_int(usage_path) or 0))
    return None


def available_memory_bytes() -> int | None:
    """The smaller of the host's MemAvailable and the container's cgroup headroom; None where neither is known."""
    known = [v for v in (_host_available_bytes(), _cgroup_available_bytes()) if v is not None]
    return min(known) if known else None


def require_memory(needed: int, what: str, fraction: float | None = None) -> None:
    """Refuse an allocation that would risk an OOM kill, before making it.

    The default allows 80% of MemAvailable. It was 55% while `astype` copied the whole frame at
    write time and the group join allocated a second one - both copies are gone (the write converts
    columns in place, the join builds from views), so the real requirement is now about 1.1x the
    frame rather than 2x.

    The old value stopped the material_master baseline by 2%: "storing MARC needs about 17.1 GB and
    only 16.7 GB is available (limit 55%)". The guard did its job - no OOM, sessions closed, the SAP
    account stayed unlocked, which is exactly why it exists - but it was refusing a run that fits.

    ``MERIDIAN_EXTRACT_MEMORY_FRACTION`` overrides it per deployment.
    """
    if fraction is None:
        try:
            fraction = float(os.environ.get("MERIDIAN_EXTRACT_MEMORY_FRACTION") or 0.80)
        except ValueError:
            fraction = 0.80
    avail = available_memory_bytes()
    if avail is None or needed <= avail * fraction:
        return
    raise ExtractionMemoryError(
        f"{what} needs about {needed / 1e9:.1f} GB and only {avail / 1e9:.1f} GB is available "
        f"(limit {int(fraction * 100)}%). Stopping before the allocation: an OOM kill cannot be "
        f"caught, so it would leave the SAP sessions open and lock the user. Raise the worker's "
        f"memory, or narrow the object's rules, and run again.")


def _join_group(merged, part, keys: list[str]):
    """Add ``part``'s columns to ``merged`` without allocating a second whole frame.

    ``merged.merge(part, on=keys, how="outer")`` builds a new frame while both inputs are still
    alive, so a wide table's peak is twice its size. Wide tables are exactly the ones this split
    exists for: MARC is 18.3M rows and its fields do not fit one RFC work area, so it is read in
    groups and merged - at ~18 GB a frame that is ~36 GB peak, which is an OOM kill on a 30 GB
    box even when the read itself succeeded.

    RFC_READ_TABLE returns rows in no defined order, so every group is sorted by the key (the
    caller sorts the first one the same way); with unique keys the rows then line up and the
    columns can simply be attached. The key comparison is the guard: if the rows still do not
    correspond exactly, fall back to the merge, which is correct for any order.
    """
    if keys:
        part = part.sort_values(keys, ignore_index=True, kind="stable")
    if keys and len(part) == len(merged):
        try:
            same = all(part[k].reset_index(drop=True).equals(merged[k].reset_index(drop=True)) for k in keys)
        except Exception:
            same = False
        if same:
            # Attach part's columns side by side. Comparing and joining column by column keeps
            # pandas' Arrow-backed strings as they are: ``to_numpy()`` on them builds a Python
            # object per cell, and on MARC (18.47M rows, 166 fields) that, or the outer merge
            # it replaced, is what took the worker past its 48 GiB limit and got it OOM-killed.
            extra = part.drop(columns=[c for c in part.columns if c in merged.columns])
            return pd.concat([merged.reset_index(drop=True), extra.reset_index(drop=True)], axis=1)
    # The fallback allocates a second whole frame. Check before doing it rather than being killed
    # mid-allocation, which would leave the SAP sessions dangling.
    require_memory(int(merged.memory_usage(deep=True).sum()) + int(part.memory_usage(deep=True).sum()),
                   "joining RFC field groups for a wide table")
    if keys:
        return merged.merge(part, on=keys, how="outer")
    return pd.concat([merged, part], axis=1)


def _logon_advice(message: str) -> str:
    """Append what the operator must do, so a locked user is not mistaken for a wrong password."""
    if any(k in message.lower() for k in _LOGON_LOCKED):
        return (message + " - the SAP user is locked or its password has expired. An SAP basis "
                          "administrator must unlock it (transaction SU01) or reset the password. "
                          "Meridian does not retry, because each failed attempt extends the lock.")
    return message


class RFCConnector(SAPConnector):
    """SAP connector backed by pyrfc / SAP NW RFC SDK."""

    def __init__(self, parallel: int = 0) -> None:
        """``parallel``: RFC connections a keyed read uses at once; 0 = MERIDIAN_RFC_PARALLEL or 2."""
        self._conn: Optional[_Conn] = None
        self._password: str = ""   # held only during an active connection
        if not parallel:
            try:
                # Two, not four. Every extra session is another logon for the same SAP user and a
                # surplus one is refused - a refusal is how a lock accumulates. With worker
                # concurrency 4 that is 8 sessions at worst instead of 16, against a typical SAP
                # limit of 6.
                parallel = int(os.environ.get("MERIDIAN_RFC_PARALLEL") or 2)
            except ValueError:
                parallel = 2
        self._parallel = max(1, min(8, parallel))
        self._open_extra: Optional[Callable[[], _Conn]] = None  # opens another connection like the primary
        self._extra: Optional[list[_Conn]] = None  # extra connections; None = not opened yet
        self._params: Optional[SAPConnectionParams] = None  # kept so read processes can log on themselves
        self._child_factory: Optional[Callable[[], RFCConnector]] = None  # tests: how a read process gets its connection
        self._read_setting = ""          # SAPConnectionParams.read_function, else MERIDIAN_RFC_READ_FUNCTION
        self._read_function = READ_TABLE  # resolved on first read
        # Page size SAP's memory quota allowed per table, learned from TSV_TNEW_PAGE_ALLOC_FAILED.
        # Kept for the connection's lifetime so the probe, each field group and the pool do not
        # each rediscover it with a slow failed call.
        self._page_size: dict[str, int] = {}
        self._oom_waits: dict[str, int] = {}
        try:
            # A hung RFC call (socket open, SAP never answers) otherwise blocks the worker
            # forever: no exception, no timeout, the reopen-on-drop path below never reached.
            self._timeout = int(os.environ.get("MERIDIAN_RFC_TIMEOUT") or 300)
        except ValueError:
            self._timeout = 300

    # ── Table reader selection ─────────────────────────────────────────────────

    @property
    def read_function(self) -> str:
        return self._read_function

    @property
    def _work_area(self) -> int:
        return READ_FUNCTIONS.get(self._read_function, 512)

    def _resolve_read_function(self) -> None:
        """Pick the table reader: an explicit setting as given, "auto" by probing RFC_FUNCTION_SEARCH."""
        setting = (self._read_setting or os.environ.get("MERIDIAN_RFC_READ_FUNCTION") or READ_TABLE).strip()
        if setting.upper() != "AUTO":
            if setting not in READ_FUNCTIONS:
                raise SAPConnectorError(f"read_function {setting!r} is not one of {', '.join(READ_FUNCTIONS)} or auto")
            self._read_function = setting
            return
        self._read_function = READ_TABLE
        for fm in AUTO_ORDER:
            try:
                found = self._rfc(self._conn, "RFC_FUNCTION_SEARCH", FUNCNAME=fm).get("FUNCTIONS") or []
            except Exception as e:  # not authorised for the search, or no such function: try the next
                logger.info("RFC_FUNCTION_SEARCH for %s failed (%s)", fm, type(e).__name__)
                continue
            if any(str(f.get("FUNCNAME", "")).strip() == fm for f in found) and self._may_call(fm):
                self._read_function = fm
                break
        logger.info("table reader: %s", self._read_function)

    def _may_call(self, fm: str) -> bool:
        """A one-row read of T000 through ``fm``: a reader that exists but the user may not call (S_RFC) is skipped."""
        try:
            assert self._conn is not None
            self._rfc(self._conn, fm, QUERY_TABLE="T000", DELIMITER="|", ROWCOUNT=1, FIELDS=[{"FIELDNAME": "MANDT"}])
            return True
        except Exception as e:  # noqa: BLE001 - not authorised, or the reader rejects the probe: try the next
            logger.info("table reader %s refused a probe read (%s)", fm, type(e).__name__)
            return False

    def _rfc(self, conn: Optional[_Conn], function: str, *, bounded: bool = False, **params) -> dict:
        """The one path every RFC call of this connector takes (a test asserts no other ``.call(`` in this file).

        The interface guard (sap/interface_register.py) refuses a function the system's interface policy does not
        allow before anything is sent, and counts every call and failure per function for the run's ledger.
        ``bounded``: bound the call to self._timeout seconds, so a hung call can be treated as a dropped connection
        instead of blocking the worker forever."""
        if conn is None:
            raise SAPConnectorError(f"RFC call {function}: not connected")
        with self.interface_guard.rfc(function, str(params.get("QUERY_TABLE") or "")):
            if not bounded:
                return conn.call(function, **params)
            pool = ThreadPoolExecutor(max_workers=1)
            try:
                return pool.submit(conn.call, function, **params).result(timeout=self._timeout)
            except FutureTimeoutError as e:
                raise SAPConnectorError(f"RFC call {function} timed out after {self._timeout}s") from e
            finally:
                pool.shutdown(wait=False)

    def _call_with_timeout(self, conn: _Conn, function: str, **params) -> dict:
        """conn.call() through the guard, bound to self._timeout seconds."""
        return self._rfc(conn, function, bounded=True, **params)

    def _read_call(self, conn: _Conn, **params) -> dict:
        """One read through the chosen reader, normalised to RFC_READ_TABLE's {FIELDS, DATA}."""
        if self._read_function == BODS_READ_TABLE:
            r = self._call_with_timeout(conn, BODS_READ_TABLE, **params)
            out = str(r.get("OUT_TABLE") or "").strip()
            data = r.get(out) if out else None
            if data is None:  # an older patch level names no OUT_TABLE: the one TBLOUT* table that holds rows
                data = next((v for k, v in r.items() if k.startswith("TBLOUT") and v), [])
            return {"FIELDS": r.get("FIELDS") or [], "DATA": data or []}
        return self._call_with_timeout(conn, self._read_function, **params)

    # ── Lifecycle ──────────────────────────────────────────────────────────────

    def connect(self, params: SAPConnectionParams) -> None:
        # Checked before anything else, including loading the driver: while SAP reports the user
        # locked, no attempt of any kind may be made, because each one extends the lock.
        wait = logon_blocked_for(params)
        if wait > 0:
            raise SAPConnectorError(
                f"not attempting logon to {_logon_key(params)}: a previous attempt reported the "
                f"user locked or the password expired, and retrying extends the lock. Waiting "
                f"{int(wait)}s. An SAP basis administrator must unlock the user (SU01) or reset "
                f"the password; a successful connection test clears this wait.")
        if self._conn is not None or self._extra is not None:
            self.close()  # a stale pool from a previous connect() would keep old params and sessions open
        try:
            import pyrfc  # optional dependency
        except ImportError:
            raise SAPConnectorError(
                "pyrfc_not_installed: build the API image with INSTALL_PYRFC=true"
            )
        self._password = params.password
        self._params = params
        self._read_setting = getattr(params, "read_function", "") or ""
        try:
            self._conn = pyrfc.Connection(**rfc_logon_kwargs(params))
        except Exception as e:
            safe = self._mask_password(str(e), params.password)
            self._password = ""
            _note_logon_failure(params, safe)
            raise SAPConnectorError(_logon_advice(safe)) from e
        # A successful logon proves the account works again (unlocked, password reset), so the
        # cooldown must lift at once - otherwise the operator unlocks the user and Meridian still
        # refuses for the remainder of the window it set itself.
        clear_logon_block(params)
        logger.info("RFC logon ok: system ref %s", hashlib.sha256(_logon_key(params).encode()).hexdigest()[:12])
        self._open_extra = lambda: pyrfc.Connection(**rfc_logon_kwargs(params))
        self._resolve_read_function()

    def close(self) -> None:
        """Close every session, and say so. A close that fails silently leaves the session open on
        SAP's side, and SAP counts an uncleaned session against the user exactly like a failed
        logon - a lock path with no OOM and no retry behind it. Swallowing the exception meant
        nobody could see it happen, so each attempt looked clean while the account drifted towards
        a lock. It is still not fatal (the process is going away either way), but it is now loud.
        """
        sessions = [c for c in [self._conn, *(self._extra or [])] if c is not None]
        closed = failed = 0
        for c in sessions:
            try:
                c.close()
                closed += 1
            except Exception as e:
                failed += 1
                logger.warning("RFC session close FAILED (%s); SAP may keep the session open and "
                               "count it against the user: %s", type(e).__name__,
                               self._mask_password(str(e), self._password or "")[:200])
        if sessions:
            logger.info("RFC sessions closed: %d ok, %d failed (of %d)", closed, failed, len(sessions))
        self._conn, self._extra, self._open_extra, self._params = None, None, None, None
        self._password = ""   # clear from memory

    def _pool(self) -> list[_Conn]:
        """The primary connection plus up to parallel-1 more, opened on first use.
        SAP may refuse extra sessions: read over the ones that opened."""
        if self._extra is None:
            self._extra = []
            while self._open_extra and len(self._extra) < self._parallel - 1:
                try:
                    self._extra.append(self._open_extra())
                except Exception as e:
                    logger.warning("extra RFC connection refused, reading over %d: %s", 1 + len(self._extra),
                                   self._mask_password(str(e), self._password))
                    break
        return [self._conn, *self._extra]

    def _reopen(self, conn: _Conn) -> _Conn:
        """Replace a dropped or timed-out session with a fresh logon, in place in the pool.
        A conn that exposes its own .reopen() (pyrfc's and the test fake's) is reopened in
        place; otherwise fall back to the login params connect() already captured."""
        reopen = getattr(conn, "reopen", None)
        if callable(reopen):
            reopen()
            return conn
        if self._open_extra is None:
            raise SAPConnectorError("cannot reopen RFC connection: not connected")
        try:
            conn.close()
        except Exception:
            pass
        new_conn = self._open_extra()
        if conn is self._conn:
            self._conn = new_conn
        elif self._extra is not None and conn in self._extra:
            self._extra[self._extra.index(conn)] = new_conn
        return new_conn

    # ── Operations ─────────────────────────────────────────────────────────────

    def read_table(
        self,
        table: str,
        fields: list[str],
        where: Optional[str] = None,
        max_rows: int = 0,
    ) -> pd.DataFrame:
        """Single read through the chosen reader (fields must fit its work area: 512 bytes for RFC_READ_TABLE)."""
        if self._conn is None:
            raise SAPConnectorError("read_table called before connect()")
        try:
            result = self._read_call(
                self._conn,
                QUERY_TABLE=table,
                FIELDS=[{"FIELDNAME": f} for f in fields],
                OPTIONS=where_options(where),
                ROWCOUNT=max_rows,
            )
        except InterfacePolicyError:
            raise
        except Exception as e:
            safe = self._mask_password(str(e), self._password)
            raise SAPConnectorError(safe) from e
        return _parse_rfc_result(result)

    def call(self, function: str, **params) -> dict:
        """Call a remote-enabled function module (DDIF_FIELDINFO_GET, RFC_SYSTEM_INFO…)."""
        if self._conn is None:
            raise SAPConnectorError(f"{function} called before connect()")
        try:
            return self._rfc(self._conn, function, **params)
        except InterfacePolicyError:
            raise
        except Exception as e:
            raise SAPConnectorError(self._mask_password(str(e), self._password)) from e

    def odp_reader(self) -> "ODPReader":
        """ODP extraction over this connection (sap/odp.py): RODPS_REPL_ODP_* through ``call``, so errors are
        password-masked SAPConnectorErrors like every other read."""
        from .odp import ODPReader
        if self._conn is None:
            raise SAPConnectorError("odp_reader called before connect()")
        return ODPReader(self.call)

    def read_table_full(
        self,
        table: str,
        fields: list[str],
        key_fields: list[str],
        where: Optional[str] = None,
        max_rows: int = 0,
        page_size: int = 50_000,
        on_progress: Optional[Callable[[int, int, int], None]] = None,
    ) -> pd.DataFrame:
        """Read any number of fields and rows.

        RFC_READ_TABLE returns rows in a 512-byte work area and in no defined
        order, so wide tables are read in column groups that each carry the
        key fields and are joined back on the key. Groups that still overflow
        are split in half. Keyed reads page by ranges of the leading key
        (``_read_ranges``); ROWSKIPS paging makes SAP hold every skipped row,
        which fails with TSV_TNEW_PAGE_ALLOC_FAILED deep into large tables and
        can repeat or miss rows because the reads have no sort order.
        ``on_progress(groups_done, groups, rows_read_in_group)`` is called after every page.
        """
        if self._conn is None:
            raise SAPConnectorError("read_table_full called before connect()")
        keys = [k for k in key_fields if k]
        rest = [f for f in dict.fromkeys(fields) if f not in keys]
        groups = self._groups(table, keys, rest)
        merged: Optional[pd.DataFrame] = None
        report = on_progress or (lambda done, n, rows: None)
        page_size = self._page_size.get(table, page_size)
        # Extra SAP sessions cost a logon each and are worth it only once a read
        # is big enough to split: probe group 1's open range on the primary
        # first, and open the pool only if that came back full.
        probe, full = None, False
        if keys and groups and self._parallel > 1:
            try:
                probe = self._read_paged(table, keys + groups[0], where, page_size, page_size)
                full = len(probe) >= page_size
            except SAPConnectorError as e:
                if not _out_of_memory(e) or (page_size <= 1000 and not self._oom_wait(table)):
                    raise
                probe, full = None, True  # SAP is already short on memory for one page: worth parallelising
                page_size = self._learn(table, max(page_size // 2, 250))
        if full and len(conns := self._pool()) > 1:
            n = len(groups)
            merged, ranges = self._read_ranges_pool(table, [keys + groups[0]], keys[0], where, page_size,
                                                    lambda rows: report(0, n, rows), None, max_rows, conns)[0]
            per = max(len(merged), 1)
            if n > 1:  # sorted like every later group, so _join_group can attach them side by side
                merged = merged.sort_values(keys, ignore_index=True, kind="stable")

            def report_rest(rows: int) -> None:  # groups 2..n read at once: report in group-sized steps
                g = min(n - 1, 1 + rows // per)
                report(g, n, rows - (g - 1) * per)
            if n > 1:
                for part, _ in self._read_ranges_pool(table, [keys + g for g in groups[1:]], keys[0], where,
                                                      self._page_size.get(table, page_size), report_rest,
                                                      ranges, 0, conns):
                    merged = _join_group(merged, part, keys)
            return merged
        ranges = None  # found by the first group, reused by the others
        for i, group in enumerate(groups):
            on_page = lambda rows: report(i, len(groups), rows)
            if keys and i == 0 and probe is not None and not full:
                part, ranges = probe, [(">=", None, None)]  # the whole table: already read by the probe above
                on_page(len(part))
            elif keys:
                part, ranges = self._read_ranges(table, keys + group, keys[0], where,
                                                 self._page_size.get(table, page_size), on_page, ranges, max_rows)
            else:
                part = self._read_paged(table, keys + group, where, max_rows, page_size, on_page)
            if merged is None:  # sorted like every later group, so _join_group can attach them side by side
                merged = part.sort_values(keys, ignore_index=True, kind="stable") if keys and len(groups) > 1 else part
            else:
                merged = _join_group(merged, part, keys)
        if merged is None:
            merged = self._read_paged(table, keys, where, max_rows, page_size)
        return merged

    def read_table_chunks(
        self,
        table: str,
        fields: list[str],
        key_fields: list[str],
        where: Optional[str] = None,
        max_rows: int = 0,
        page_size: int = 50_000,
        on_progress: Optional[Callable[[int, int, int], None]] = None,
    ) -> Iterator[pd.DataFrame]:
        """``read_table_full`` for tables too big to hold: one frame per range of the leading key.

        All column groups of a range are read and joined before the next range, so memory holds
        about one page. Ranges are disjoint, so a key never spans two frames. ``max_rows``
        stops after the range that reaches it. Needs ``key_fields``.
        """
        if self._conn is None:
            raise SAPConnectorError("read_table_chunks called before connect()")
        keys = [k for k in key_fields if k]
        rest = [f for f in dict.fromkeys(fields) if f not in keys]
        groups = self._groups(table, keys, rest) or [[]]
        report = on_progress or (lambda done, n, rows: None)
        size = self._page_size.get(table) or int(os.environ.get("MERIDIAN_RFC_PAGE") or page_size)
        if len(groups) > 1 and (procs := self._procs()) > 1 and (pool := self._start_pool(procs)):
            yield from self._chunks_procs(pool, procs, table, keys, groups, where, size, max_rows, report)
            return
        todo, rows, probed = [(">=", None, None)], 0, False
        # ponytail: group 1 finds the ranges one call at a time; only the other groups run in parallel
        while todo and not (max_rows and rows >= max_rows):
            r = todo.pop(0)
            try:
                part = self._read_paged(table, keys + groups[0], _range_where(where, keys[0], r),
                                        0 if r[0] == "=" else size, size)
            except SAPConnectorError as e:
                if not _out_of_memory(e) or size <= 1000:
                    raise
                size = self._learn(table, size // 2)
                todo.insert(0, r)
                continue
            if r[0] != "=" and len(part) >= size:
                # one-group table whose first page is full: it is big, so hand it to the read processes
                if len(groups) == 1 and rows == 0 and not probed:
                    probed = True
                    if (procs := self._procs()) > 1 and (pool := self._start_pool(procs)):
                        yield from self._chunks_procs(pool, procs, table, keys, groups, where, size, max_rows, report)
                        return
                todo[:0] = _split(part, keys[0], r)
                continue
            if len(groups) > 1:
                part = part.sort_values(keys, ignore_index=True, kind="stable")
                others = [keys + g for g in groups[1:]]
                if self._parallel > 1 and len(conns := self._pool()) > 1:
                    parts = self._read_ranges_pool(table, others, keys[0], where, size, lambda n: None, [r], 0, conns)
                else:
                    parts = [self._read_ranges(table, f, keys[0], where, self._page_size.get(table, size),
                                               lambda n: None, [r]) for f in others]
                for p, _ in parts:
                    part = _join_group(part, p, keys)
                size = self._page_size.get(table, size)
            rows += len(part)
            report(0, 1, rows)
            yield part

    @staticmethod
    def _procs() -> int:
        """Read processes for a wide table: MERIDIAN_RFC_PROCS, default 3, 1 = read in this process."""
        try:
            return max(1, min(8, int(os.environ.get("MERIDIAN_RFC_PROCS") or 3)))
        except ValueError:
            return 3

    def _start_pool(self, procs: int) -> Optional[ProcessPoolExecutor]:
        """Processes that each log on to SAP and read key ranges, or None (read in this process).

        Parsing a wide read is Python work: it holds one core however many connections feed it, and
        threads share that core. Each process is one more SAP session for the user, so the default
        is small. A pool that cannot start (daemonic parent, no SAP logon) costs only the speed-up.
        """
        factory = self._child_factory or (self._params and functools.partial(_open_child, self._params))
        if not factory:
            return None
        pool = None
        try:
            pool = ProcessPoolExecutor(procs, mp_context=multiprocessing.get_context("spawn"),
                                       initializer=_child_init, initargs=(factory,))
            pool.submit(_child_ping).result(timeout=300)
        except Exception as e:
            logger.warning("read processes did not start, reading in one process: %s: %s", type(e).__name__,
                           self._mask_password(str(e), self._password)[:200])
            if pool:
                pool.shutdown(wait=False, cancel_futures=True)
            return None
        return pool

    def _key_ranges(self, table: str, keys: list[str], where: Optional[str], size: int) -> Iterator[tuple]:
        """Disjoint key ranges that each hold under ``size`` rows, found by reading the keys alone.

        A full page is split at its quartiles and read again, so the partition does not depend on
        the order RFC_READ_TABLE returns rows in.
        """
        todo = [(">=", None, None)]
        while todo:
            r = todo.pop(0)
            try:
                page = self._read_paged(table, keys, _range_where(where, keys[0], r), 0 if r[0] == "=" else size, size)
            except SAPConnectorError as e:
                if not _out_of_memory(e) or size <= 1000:
                    raise
                size = self._learn(table, size // 2)
                todo.insert(0, r)
                continue
            if r[0] != "=" and len(page) >= size:
                todo[:0] = _split(page, keys[0], r)
            elif len(page):
                yield r

    def _chunks_procs(self, pool: ProcessPoolExecutor, procs: int, table: str, keys: list[str],
                      groups: list[list[str]], where: Optional[str], size: int, max_rows: int,
                      report: Callable[[int, int, int], None]) -> Iterator[pd.DataFrame]:
        """``read_table_chunks`` with each range read and joined in a read process.

        At most 2 x procs ranges are in flight, so memory is that many ranges. Frames come back
        in key order.
        """
        window: deque[Future] = deque()
        rows = 0
        fields = [keys + g for g in groups]
        try:
            ranges = self._key_ranges(table, keys, where, size)
            for r in chain(ranges, [None]):  # None: drain
                if r is not None:
                    window.append(pool.submit(_child_read, table, fields, keys, where, r, size))
                while window and (r is None or len(window) >= 2 * procs or window[0].done()):
                    part, calls = window.popleft().result()
                    self.interface_guard.ledger.merge(calls)  # the read process's SAP calls join this run's
                    rows += len(part)
                    report(0, 1, rows)
                    yield part
                    if max_rows and rows >= max_rows:
                        return
        finally:
            pool.shutdown(wait=False, cancel_futures=True)

    def _oom_wait(self, table: str) -> bool:
        """At the page-size floor, HANA memory is short for reasons a smaller page does not cure
        (MARC failed at 781 rows after 7.5 hours). Wait and read the same range again, a few
        times per table, instead of losing the table."""
        n = self._oom_waits.get(table, 0)
        if n >= _OOM_RETRIES:
            return False
        self._oom_waits[table] = n + 1
        logger.warning("%s: SAP still out of memory at the page-size floor, waiting %ds (%d/%d)",
                       table, _OOM_WAIT_S, n + 1, _OOM_RETRIES)
        time.sleep(_OOM_WAIT_S)
        return True

    def _learn(self, table: str, page_size: int) -> int:
        """Record a smaller page size for ``table`` after SAP ran out of memory, and log it."""
        logger.warning("%s: SAP out of memory, page size now %d", table, page_size)
        self._page_size[table] = page_size
        return page_size

    def _groups(self, table: str, keys: list[str], rest: list[str]) -> list[list[str]]:
        """Split non-key fields into groups whose RFC work area fits 512 bytes.

        Packs by the field widths the NO_DATA probe returns: some systems do not
        raise DATA_BUFFER_EXCEEDED on a NO_DATA call, only on the real read.
        Probes that do raise it are split in half.
        """
        if not rest:
            return []
        try:
            meta = self._read_call(self._conn, QUERY_TABLE=table, NO_DATA="X",
                                   FIELDS=[{"FIELDNAME": f} for f in keys + rest]).get("FIELDS") or []
        except InterfacePolicyError:
            raise
        except Exception as e:
            if "DATA_BUFFER_EXCEEDED" not in str(e) or len(rest) == 1:
                if len(rest) == 1:
                    raise SAPConnectorError(
                        self._mask_password(f"{table}: cannot read field {rest[0]}: {e}", self._password)
                    ) from e
                raise SAPConnectorError(self._mask_password(str(e), self._password)) from e
            mid = len(rest) // 2
            return self._groups(table, keys, rest[:mid]) + self._groups(table, keys, rest[mid:])
        width = {str(m.get("FIELDNAME", "")).strip(): int(m.get("LENGTH") or 0) for m in meta}
        if not all(f in width for f in rest):
            return [rest]  # no widths to pack by: the probe accepted the fields together
        free = self._work_area - sum(width.get(k, 0) for k in keys)
        groups: list[list[str]] = [[]]
        for f in rest:
            if groups[-1] and sum(width[g] for g in groups[-1]) + width[f] > free:
                groups.append([])
            groups[-1].append(f)
        return groups

    def _read_ranges(self, table: str, fields: list[str], key: str, where: Optional[str], page_size: int,
                     on_page: Callable[[int], None], ranges: Optional[list] = None,
                     max_rows: int = 0) -> tuple[pd.DataFrame, list]:
        """Read in ranges of ``key`` that each fit one call of ``page_size`` rows.

        A range that comes back full is split at the quartiles of the rows it
        returned and read again; a single key value that fills a page on its
        own is paged with ROWSKIPS. Ranges are read in key order and reading
        stops once ``max_rows`` (0 = no limit) is reached, so a capped read is
        the lowest keys. Returns the rows and the ranges used.
        Ranges are (op, lo, hi): ``key op lo AND key < hi``, None = open.
        """
        # ponytail: an overflowing range costs one discarded page; seed ranges from SAP
        # row counts if that ever dominates
        todo, done, pages, rows = list(ranges or [(">=", None, None)]), [], [], 0
        while todo and not (max_rows and rows >= max_rows):
            op, lo, hi = todo.pop(0)
            try:
                page = self._read_paged(table, fields, _range_where(where, key, (op, lo, hi)),
                                        0 if op == "=" else page_size, page_size)
            except SAPConnectorError as e:
                # SAP's memory quota per call can hold fewer rows than page_size
                if not _out_of_memory(e) or (page_size <= 1000 and not self._oom_wait(table)):
                    raise
                page_size = self._learn(table, max(page_size // 2, 250)) if page_size > 1000 else page_size
                todo.insert(0, (op, lo, hi))
                continue
            if op != "=" and len(page) >= page_size:
                todo[:0] = _split(page, key, (op, lo, hi))
                continue
            pages.append(page)
            done.append((op, lo, hi))
            rows += len(page)
            on_page(rows)
        return pd.concat(pages, ignore_index=True), done

    def _read_ranges_pool(self, table: str, groups: list[list[str]], key: str, where: Optional[str],
                          page_size: int, on_rows: Callable[[int], None], ranges: Optional[list], max_rows: int,
                          conns: list[_Conn]) -> list[tuple[pd.DataFrame, list]]:
        """``_read_ranges`` for each field list in ``groups``, over several connections at once.

        Every (group, range) is a separate read; a full page is split and its
        parts queued, like the serial read. Each connection serves one read at
        a time. Pages are joined in key order, not completion order. A capped
        read stops once the ranges below every pending one hold ``max_rows``,
        so it returns the same lowest keys as the serial read. ``on_rows`` is
        called on the caller's thread only. Returns (rows, ranges) per group.
        """
        # A heap keyed on key order: pushing a range's split/retry is O(log n),
        # against resorting the whole list (and recomputing _range_order for
        # every entry) after every completed read.
        seq = count()  # tiebreak so entries with an equal key never compare r itself
        def entry(g: int, r: tuple) -> tuple:
            return (_range_order(r), g, next(seq), r)
        todo = [entry(g, r) for g in range(len(groups)) for r in (ranges or [(">=", None, None)])]
        heapq.heapify(todo)
        pages: list[dict] = [{} for _ in groups]
        free: queue.Queue[_Conn] = queue.Queue()
        for c in conns:
            free.put(c)

        def read(g: int, r: tuple, size: int) -> pd.DataFrame:
            conn = free.get()
            try:
                return self._read_paged(table, groups[g], _range_where(where, key, r),
                                        0 if r[0] == "=" else size, size, conn=conn)
            finally:
                free.put(conn)

        rows = 0
        running: dict[Future, tuple[int, tuple, int]] = {}
        with ThreadPoolExecutor(max_workers=len(conns)) as pool:
            try:
                while todo or running:
                    while todo and len(running) < len(conns):
                        _, g, _, r = heapq.heappop(todo)
                        running[pool.submit(read, g, r, page_size)] = (g, r, page_size)
                    finished, _ = wait(running, return_when=FIRST_COMPLETED)
                    for f in finished:
                        g, r, size = running.pop(f)
                        try:
                            page = f.result()
                        except SAPConnectorError as e:
                            # SAP's memory quota per call can hold fewer rows than page_size
                            if not _out_of_memory(e) or (size == page_size and page_size <= 1000
                                                         and not self._oom_wait(table)):
                                raise
                            if size == page_size and page_size > 1000:  # not already halved by another read
                                page_size = self._learn(table, page_size // 2)
                            heapq.heappush(todo, entry(g, r))
                            continue
                        if r[0] != "=" and len(page) >= size:
                            for s in _split(page, key, r):
                                heapq.heappush(todo, entry(g, s))
                            continue
                        pages[g][r] = page
                        rows += len(page)
                        on_rows(rows)
                    pending = [r for _, r, _ in running.values()] + ([todo[0][3]] if todo else [])
                    if max_rows and _capped(pages[0], pending, max_rows):
                        break
            finally:
                for f in running:
                    f.cancel()
        out = []
        for p in pages:
            done = sorted(p, key=_range_order)
            if max_rows:  # serial semantics: ranges in key order until the cap is reached
                total, keep = 0, []
                for r in done:
                    if total >= max_rows:
                        break
                    keep.append(r)
                    total += len(p[r])
                done = keep
            out.append((pd.concat([p[r] for r in done], ignore_index=True), done))
        return out

    def _read_paged(self, table: str, fields: list[str], where: Optional[str],
                    max_rows: int, page_size: int, on_page: Callable[[int], None] = lambda rows: None,
                    conn: Optional[_Conn] = None) -> pd.DataFrame:
        conn = conn or self._conn
        if conn is None:
            raise SAPConnectorError("cannot read table: not connected")
        pages, skip, drops = [], 0, 0
        while True:
            want = page_size if not max_rows else min(page_size, max_rows - skip)
            if want <= 0:
                break
            try:
                result = self._read_call(
                    conn, QUERY_TABLE=table, FIELDS=[{"FIELDNAME": f} for f in fields],
                    OPTIONS=where_options(where), ROWSKIPS=skip, ROWCOUNT=want,
                )
            except Exception as e:
                # A dropped or timed-out session on a read that has run for an hour should cost one
                # page, not the table: reopen this connection and read the same page again, twice at most.
                if _dropped(e) and drops < _MAX_DROPS:
                    drops += 1
                    logger.warning("%s: RFC connection dropped at row %d, reopening (%d/%d)", table, skip, drops, _MAX_DROPS)
                    try:
                        conn = self._reopen(conn)
                        continue
                    except Exception as e2:
                        raise SAPConnectorError(self._mask_password(str(e2), self._password)) from e2
                raise SAPConnectorError(self._mask_password(str(e), self._password)) from e
            page = _parse_rfc_result(result)
            if page.empty and not pages:
                page = pd.DataFrame(columns=[f["FIELDNAME"].strip() for f in result.get("FIELDS", [])] or fields)
            pages.append(page)
            skip += len(page)
            on_page(skip)
            if len(page) < want:
                break
        return pd.concat(pages, ignore_index=True) if pages else pd.DataFrame(columns=fields)

    def count_rows(self, tables: list[str]) -> dict[str, int]:
        """SAP's own row count per table (EM_GET_NUMBER_OF_ENTRIES, client-specific
        COUNT(*)) — the reference an unfiltered extraction must match. {} when the
        function is not available to this user."""
        if self._conn is None or not tables:
            return {}
        try:
            r = self._rfc(self._conn, "EM_GET_NUMBER_OF_ENTRIES", IT_TABLES=[{"TABNAME": t} for t in tables])
            return {str(x.get("TABNAME", "")).strip(): int(x.get("TABROWS") or 0) for x in r.get("IT_TABLES", [])}
        except InterfacePolicyError:
            return {}  # the policy refuses the count: no reconciliation, and no second refusal per table
        except Exception:
            if len(tables) == 1:
                return {}
        out: dict[str, int] = {}  # one unreadable table: count the others one by one
        for t in tables:
            out.update(self.count_rows([t]))
        return out

    def payroll_totals(self, keys: list[tuple[str, str]], chunk: int = 2000) -> tuple[pd.DataFrame, int]:
        """Wage-type totals per payroll result (PERNR, SEQNR) from the customer-installed,
        read-only Z_MERIDIAN_PAYROLL_TOTALS (sap/abap/, docs/payroll-rfc.md). Returns
        (ZMERIDIAN_PAYRT rows, results the caller was not authorised to read)."""
        rows: list[dict] = []
        skipped = 0
        for i in range(0, len(keys), chunk):
            r = self.call(PAYROLL_FUNCTION, IT_RESULTS=[{"PERNR": p, "SEQNR": q} for p, q in keys[i:i + chunk]])
            rows += r.get("ET_TOTALS") or []
            skipped += int(r.get("EV_SKIPPED") or 0)
        df = pd.DataFrame(rows, columns=PAYROLL_FIELDS) if rows else pd.DataFrame(columns=PAYROLL_FIELDS)
        return df[PAYROLL_FIELDS].astype(str).apply(lambda c: c.str.strip()), skipped

    def execute_bapi(self, call: BAPICall) -> dict:
        if self._conn is None:
            raise SAPConnectorError("execute_bapi called before connect()")
        try:
            return self._rfc(self._conn, call.bapi_name, **call.params)
        except InterfacePolicyError:
            raise  # already names the interface and carries no secret
        except Exception as e:
            safe = self._mask_password(str(e), self._password)
            raise SAPConnectorError(safe) from e

    def ping(self) -> bool:
        if self._conn is None:
            return False
        try:
            self._rfc(self._conn, "RFC_PING")
            return True
        except Exception as e:
            # Kept for the connection test: a logged-on user without S_RFC for RFC_PING
            # otherwise reads as a bare "Ping failed" while the SAP GUI logon works.
            self.ping_error = self._mask_password(str(e), self._password or "")[:300]
            return False


_MAX_DROPS = 2
_OOM_RETRIES = 5
_OOM_WAIT_S = 120


_CHILD: dict = {}  # a read process's own connection


def _open_child(params: SAPConnectionParams) -> RFCConnector:
    conn = RFCConnector(parallel=1)
    conn.connect(params)
    return conn


def _child_init(factory: Callable[[], RFCConnector]) -> None:
    _CHILD["conn"] = conn = factory()
    # a pool process ends without atexit; an unclosed session still counts against the SAP user
    multiprocessing.util.Finalize(None, conn.close, exitpriority=10)


def _child_ping() -> bool:
    return "conn" in _CHILD


def _child_read(table: str, fields: list[list[str]], keys: list[str], where: Optional[str], r: tuple,
                size: int) -> tuple[pd.DataFrame, list[dict]]:
    """Every field group of key range ``r``, read in this process and joined on the key; with the SAP calls this
    process made for it (its interface ledger, drained), which the parent adds to the run's."""
    conn: RFCConnector = _CHILD["conn"]
    parts = []
    for f in fields:
        while True:
            try:
                parts.append(conn._read_paged(table, f, _range_where(where, keys[0], r), 0 if r[0] == "=" else size, size))
                break
            except SAPConnectorError as e:
                if not _out_of_memory(e) or size <= 1000:
                    raise
                size = conn._learn(table, size // 2)
    part = parts[0].sort_values(keys, ignore_index=True, kind="stable")
    for p in parts[1:]:
        part = _join_group(part, p, keys)
    return part, conn.interface_guard.ledger.drain()


def _dropped(e: Exception) -> bool:
    """True for a broken RFC session (network drop, gateway timeout), not for an ABAP or logon error."""
    m = str(e)
    return (type(e).__name__ == "CommunicationError" or "RFC_CLOSED" in m
            or "connection to partner" in m or "timed out after" in m)


def _out_of_memory(e: Exception) -> bool:
    """True when SAP could not hold one page: the ABAP heap, or the database under it.

    On HANA a page too big for the statement memory comes back from RFC_READ_TABLE as
    OPTION_NOT_VALID with a SAIS DB_Error (SQL code 4 out of memory, 129 transaction
    rolled back, 1024 and others seen on ADRC, AUSP and EORD). A smaller page reads.
    The same HANA out of memory can also surface as DBSQL_SQL_ERROR with SQL code 4
    (seen on MARC with 239 fields, reported against TDDAT) or 129 (seen on MBEW at page 25000).
    """
    m = str(e)
    return ("TSV_TNEW_PAGE_ALLOC_FAILED" in m or "DB_Error" in m
            or ("DBSQL_SQL_ERROR" in m and re.search(r"SQL code: (4|129)\b", m) is not None))


# ── RFC_READ_TABLE helpers ─────────────────────────────────────────────────────


def _literal(value) -> str:
    return "'" + str(value).replace("'", "''") + "'"


def _range_where(where: Optional[str], key: str, r: tuple) -> str:
    """WHERE for the key range (op, lo, hi): ``key op lo AND key < hi``, None = open."""
    op, lo, hi = r
    return " AND ".join(c for c in (
        where, lo is not None and f"{key} {op} {_literal(lo)}",
        hi is not None and f"{key} < {_literal(hi)}") if c)


def _split(page: pd.DataFrame, key: str, r: tuple) -> list[tuple]:
    """Split a range that filled a page at the quartiles of the keys it returned."""
    op, lo, hi = r
    values = sorted(set(page[key]))
    cuts = sorted({values[len(values) * j // 4] for j in (1, 2, 3)} | {values[-1]})
    cuts = [c for c in cuts if lo is None or c > lo]
    if not cuts:  # every row returned has key == lo
        return [("=", lo, None), (">", lo, hi)]
    edges = [lo, *cuts, hi]
    return [(op if a == lo else ">=", a, b) for a, b in zip(edges, edges[1:])]


def _range_order(r: tuple) -> tuple:
    """Sort key putting ranges in key order: open start first, ``= lo`` before ``> lo``."""
    op, lo, _ = r
    return (lo is not None, "" if lo is None else str(lo), op != "=")


def _capped(pages: dict, pending: list[tuple], max_rows: int) -> bool:
    """True once the finished ranges below every pending range hold ``max_rows`` rows."""
    # ponytail: O(ranges) per call, so O(ranges^2) over a capped read. Fine at a
    # 5M-row cap (tens of pages); keep a running prefix total if caps grow much past that.
    frontier = min(map(_range_order, pending), default=None)
    total = sum(len(p) for r, p in pages.items() if frontier is None or _range_order(r) < frontier)
    return total >= max_rows


def where_options(where: Optional[str]) -> list[dict]:
    """Split a WHERE clause into RFC_READ_TABLE OPTIONS lines (≤72 chars each).

    Breaks only between tokens and never inside a quoted literal. Parentheses
    and commas become separate tokens — ABAP dynamic WHERE needs blanks around
    parentheses anyway ("IN ( 'A' , 'B' )").
    """
    if not where:
        return []
    tokens = re.findall(r"'(?:[^']|'')*'|[(),]|[^\s(),']+", where)
    lines, cur = [], ""
    for tok in tokens:
        if len(tok) > 72:
            raise SAPConnectorError(f"WHERE token longer than 72 characters: {tok[:20]}…")
        cand = f"{cur} {tok}" if cur else tok
        if len(cand) > 72:
            lines.append(cur)
            cur = tok
        else:
            cur = cand
    if cur:
        lines.append(cur)
    return [{"TEXT": line} for line in lines]


# ── RFC_READ_TABLE parser ──────────────────────────────────────────────────────
# Single canonical implementation — replaces the duplicates in connect.py
# and run_sync.py.

_WORK_AREA = 512  # bytes in RFC_READ_TABLE's DATA-WA (READ_FUNCTIONS has each reader's)


def _parse_rfc_result(result: dict) -> pd.DataFrame:
    """Parse RFC_READ_TABLE result into a pandas DataFrame.

    RFC_READ_TABLE returns:
      FIELDS: list of {FIELDNAME, OFFSET, LENGTH, TYPE, FIELDTEXT}
      DATA:   list of {WA: "value1value2..."} — fixed-width positional strings
    """
    fields_meta = result.get("FIELDS", [])
    data_rows = result.get("DATA", [])

    if not fields_meta:
        return pd.DataFrame()

    field_names = [f["FIELDNAME"].strip() for f in fields_meta]
    field_offsets = [
        (int(f.get("OFFSET", 0)), int(f.get("OFFSET", 0)) + int(f.get("LENGTH", 0)))
        for f in fields_meta
    ]
    if not data_rows:
        return pd.DataFrame([], columns=field_names)
    return _slice_columns([row.get("WA") or "" for row in data_rows], field_names, field_offsets)


def _slice_columns(was: list[str], names: list[str], offsets: list[tuple[int, int]]) -> pd.DataFrame:
    """The fixed-width ``was`` cut into one blank-trimmed column per (start, end) offset, in arrow.

    One Python slice per cell was the extraction's bottleneck: MARC is 150M+ rows, and cutting
    ~200 fields of each in the interpreter kept a worker at one core. Here the rows are joined into
    one buffer and every column is a strided copy of it, converted and trimmed in arrow's C++.
    Non-ASCII rows (a Unicode system) cannot be cut by byte offset and go through arrow's
    code-point slice, which is slower but gives the same cells.
    """
    import numpy as np
    import pyarrow as pa
    import pyarrow.compute as pc

    n = len(was)
    width = max(max(e for _, e in offsets), max(map(len, was)))
    joined = "".join([w.ljust(width) for w in was])
    if joined.isascii() and all(e > s for s, e in offsets):
        grid = np.frombuffer(joined.encode("ascii"), dtype=np.uint8).reshape(n, width)
        cols = [pa.Array.from_buffers(pa.binary(e - s), n, [None, pa.py_buffer(np.ascontiguousarray(grid[:, s:e]))])
                .cast(pa.string()) for s, e in offsets]
    else:
        arr = pa.array(was, type=pa.string())
        cols = [pc.utf8_slice_codeunits(arr, s, e) for s, e in offsets]
    return pa.Table.from_arrays([pc.utf8_trim(c, characters=" ") for c in cols], names=names).to_pandas()
