"""Connectivity Manager -- orchestrates connections, extraction, and config sync.

Coordinates:
1. System registration with type-aware credential storage
2. Connection testing for all system types
3. Module-aware data extraction
4. Config (SPRO/FO) extraction and caching
5. Connection health monitoring
"""

import contextlib
import json
import logging
import re
import time
import uuid
from dataclasses import dataclass, field, replace
from typing import TYPE_CHECKING, Any, Callable, Iterator, Optional

import httpx
import pandas as pd
from sqlalchemy import text
from sqlalchemy.orm import Session

from api.middleware.cache import invalidate_tenant_cache

from sap.base import (
    SAPConnectionParams,
    rfc_route_params,
    CloudConnectionParams,
    CloudSAPConnector,
    SAPConnectorError,
)
from sap.rfc import PAYROLL_FUNCTION, PAYROLL_TABLE
from sap.extraction_registry import (
    get_extraction_targets,
    get_available_modules,
    preview_sources,
    ExtractionTarget,
)

if TYPE_CHECKING:
    from sap.extraction_plan import TablePlan
    from sap.rfc import RFCConnector

logger = logging.getLogger("meridian.connectivity_manager")

RFC_SYSTEM_TYPES = ("ecc", "s4hana_onprem", "ewm")
CLOUD_SYSTEM_TYPES = ("successfactors", "concur", "ariba", "s4hana_cloud", "btp", "fieldglass")
# SF source note marking an entity read for the relationship's related person (a dependent)
RELATED = "@related"
# Source rows above which a plain table read is streamed to storage one key range at a time.
STREAM_ROWS = 2_000_000


def _put_blob(name: str, data: bytes) -> None:
    """Instance-move file content into the uploads bucket; raises so a lost file fails the set, not the load."""
    from api.config import settings
    from api.services.storage import upload_file
    upload_file(settings.minio_bucket_uploads, name, data, suppress=False)


def _not_found(e: Exception) -> bool:
    """An OData 404: the entity is not enabled in this tenant. The HTTP status decides when the
    error carries one; the message (which includes the URL) is only a fallback."""
    if isinstance(e.__cause__, httpx.HTTPStatusError):
        return e.__cause__.response.status_code == 404
    return e.__cause__ is None and bool(re.search(r"\b404\b|is not found", str(e)))


def _asof_join(left: pd.DataFrame, right: pd.DataFrame, on: list[str]) -> pd.DataFrame:
    """Each history row of ``left`` takes the ``right`` record in force on its ``__asof`` date: the latest right
    record that starts on or before it, else the earliest one. Undated rows take the first right record."""
    right = right.dropna(subset=["__asof"]).assign(__hit=True).sort_values("__asof", kind="stable")
    left = left.assign(__row=range(len(left)))
    dated = left[left["__asof"].notna()].sort_values("__asof", kind="stable").reset_index(drop=True)
    back = pd.merge_asof(dated, right, on="__asof", by=on, direction="backward")
    fwd = pd.merge_asof(dated, right, on="__asof", by=on, direction="forward")
    miss = back["__hit"].isna().to_numpy()
    back.loc[miss] = fwd.loc[miss]
    undated = left[left["__asof"].isna()].merge(
        right.drop(columns="__asof").drop_duplicates(subset=on), how="left", on=on)
    return (pd.concat([back, undated], ignore_index=True).sort_values("__row", kind="stable")
            .drop(columns=["__row", "__hit"]).reset_index(drop=True))


def _primary_first(df: pd.DataFrame, col: str) -> pd.DataFrame:
    """Rows whose isPrimary flag is true first, so first-row-per-key keeps the primary record."""
    if col not in df.columns:
        return df
    vals = df[col]
    if isinstance(vals, pd.DataFrame):  # duplicate column names: the first copy carries the flag
        vals = vals.iloc[:, 0]
    flag = vals.astype(str).str.strip().str.lower().isin({"true", "1", "y", "yes", "x"})
    return df.iloc[(~flag).to_numpy().argsort(kind="stable")]


_START_NAMES = ("START_DATE", "EFFECTIVE_DATE", "EFFECTIVE_START_DATE")


def _mark_current(df: pd.DataFrame, table: str, key_cols: list[str], hist_keys: list[str]) -> pd.DataFrame:
    """Add ``{table}.IS_CURRENT`` ('true'/'false'). Every historic row is kept; per business key (the
    table key without its date and sequence columns) the current row is the latest start on or before
    today, highest seqNumber on a tie. SF effective dating is gapless, so that is the row whose
    effectiveEndDate is 9999-12-31 or covers today. A key with only future rows has no current row.
    Undated tables and undated rows are current. The flag is a column for rules, fills and views to use;
    the run itself scores every row and the move loads all."""
    col = f"{table}.IS_CURRENT"
    starts = [c for c in dict.fromkeys(hist_keys + [f"{table}.{n}" for n in _START_NAMES]) if c in df.columns]
    if not len(df) or not starts:
        return df.assign(**{col: "true"})
    seq = f"{table}.SEQ_NUMBER"
    biz = [c for c in key_cols if c in df.columns and c not in starts and c != seq]
    s = df[starts[0]].astype("string").str[:10]
    in_force = s.where(s <= pd.Timestamp.today().strftime("%Y-%m-%d"))
    w = pd.DataFrame({"s": in_force, "q": pd.to_numeric(df[seq], errors="coerce") if seq in df.columns else 0,
                      "k": list(zip(*[df[c].astype("string").fillna("") for c in biz])) if biz else 0},
                     index=df.index)
    w = w.dropna(subset=["s"]).assign(q=lambda x: x["q"].fillna(-1)).sort_values(["s", "q"], ascending=False, kind="stable")
    # every row tied with the latest one is current: a joined table (COMPINFO = compensation x pay
    # components) has one row per pay component on the record in force, and all of them are current
    top = w[~w["k"].duplicated()].set_index("k")[["s", "q"]]
    t = w.join(top, on="k", rsuffix="_t")
    current = pd.Series(False, index=df.index)
    current[t.index[((t["s"] == t["s_t"]) & (t["q"] == t["q_t"])).to_numpy()]] = True
    current |= s.isna()
    return df.assign(**{col: current.map({True: "true", False: "false"})})

def _status(e: Exception) -> int | None:
    """The HTTP status behind a connector error, when it carries one."""
    return e.__cause__.response.status_code if isinstance(e.__cause__, httpx.HTTPStatusError) else None


class _SFPageError(Exception):
    """A server page after the first failed: the set is reported, its partial read never stored."""


def _sf_pages(connector, ent: str, **kw):
    """An SF entity set as an iterator of DataFrames, one per server page, so the caller holds one page at a
    time. The first page is read now, so its error (404, the 400 that refuses fromDate) is raised here; a later
    page's error is raised as _SFPageError. A connector without iter_entity_set gives its whole read as one."""
    if not callable(getattr(type(connector), "iter_entity_set", None)):
        return iter([connector.read_entity_set(ent, **kw)])
    pages = (pd.DataFrame(p) for p in connector.iter_entity_set(ent, **kw) if p)
    first = next(pages, None)

    def rest():
        nonlocal first
        if first is not None:
            df, first = first, None
            yield df
        while True:
            try:
                df = next(pages)
            except StopIteration:
                return
            except Exception as e:
                raise _SFPageError(str(e)[:300]) from e
            yield df
    return rest()


def _unspool(path: str):
    """The page frames a reader pickled to ``path`` (written by this process, never from outside), in order."""
    import pickle

    with open(path, "rb") as fh:
        while True:
            try:
                yield pickle.load(fh)
            except EOFError:
                return


def _sf_structures(df: pd.DataFrame, entry: dict, parents: list[dict] | None = None) -> pd.DataFrame:
    """One raw SF page without its structure columns. A deferred navigation ({"__deferred": ...}) is a link, read
    by the child pass (sap/sf_children.py); any other dict or list column is listed in ``entry["dropped_columns"]``,
    never dropped silently. A composite MDF child (``parents``, sap/sf_children.by_child) gets ``__parent_key__``,
    its parent's $metadata key as ``k=v|k=v``, from its own ``<Parent>_<key>`` columns."""
    from sap.sf_children import PARENT_KEY

    drop, listed = [], []
    for c in df.columns:
        if c.startswith("__"):
            drop.append(c)
            continue
        kinds = {type(v) for v in df[c] if isinstance(v, (dict, list, bytes, bytearray))}
        if not kinds:
            continue
        drop.append(c)
        if any(not (isinstance(v, dict) and "__deferred" in v) for v in df[c] if isinstance(v, (dict, list, bytes,
                                                                                               bytearray))):
            listed.append(c)
    if listed:
        entry["dropped_columns"] = sorted(set(entry.get("dropped_columns") or ()) | set(listed))
    df = df.drop(columns=drop)
    comp = next((lk for lk in parents or () if lk["link"] == "composite"
                 and all(col in df.columns for col in lk["columns"])), None)
    if comp is not None:
        df[PARENT_KEY] = ["|".join(f"{p}={v}" for p, v in zip(comp["columns"].values(), row))
                          for row in df[list(comp["columns"])].itertuples(index=False)]
    return df


def _bad_property(e: Exception, entity: str) -> str | None:
    """The property an SF 400 ('[COE0003]Bad property expression: Ent/prop', '[COE0021]Invalid property
    names: Ent/prop') rejects, as it appears in $select."""
    if not (isinstance(e.__cause__, httpx.HTTPStatusError) and e.__cause__.response.status_code == 400):
        return None
    m = re.search(rf"(?:Bad property expression|Invalid property names?):\s*{re.escape(entity)}/([\w/]+)", str(e))
    return m.group(1) if m else None


def baseline_key(system_type: str) -> str:
    """Map a sap_systems.system_type to its BASELINE_CONFIG / registry key."""
    return {"s4hana_onprem": "ecc", "ewm": "ewms"}.get(system_type, system_type)


def connect_sap_system(system_type: str, params: dict):
    """Build and connect the correct SAP connector for a system_type.

    `params` must carry the fields for that system_type, as built by
    `ConnectivityManager._build_connection_params()`. Shared by the
    connectivity manager (extraction/config-sync) and the systems API
    (test-connection) so there is exactly one dispatch table for
    system_type -> connector. Caller owns the returned connector's
    lifecycle and must call close().
    """
    if system_type in RFC_SYSTEM_TYPES:
        from sap import get_connector
        rfc = get_connector()
        rfc.connect(SAPConnectionParams(
            host=params["host"],
            client=params["client"],
            sysnr=params["sysnr"],
            user=params["user"],
            password=params["password"],
            read_function=params.get("read_function") or "",
            extraction_path=params.get("extraction_path") or "",
            saprouter=params.get("saprouter") or "",
            snc_mode=bool(params.get("snc_mode")),
            snc_partnername=params.get("snc_partnername") or "",
            snc_qop=params.get("snc_qop") or "",
            snc_myname=params.get("snc_myname") or "",
            interface_policy=params.get("interface_policy") or "",
        ))
        return rfc

    elif system_type == "successfactors":
        from sap.successfactors import SuccessFactorsConnector
        connector: CloudSAPConnector = SuccessFactorsConnector()
        connector.connect(CloudConnectionParams(
            interface_policy=params.get("interface_policy") or "",
            base_url=params["base_url"],
            company_id=params.get("company_id", ""),
            auth_type=params.get("auth_type") or "basic",
            username=params.get("username", ""),
            password=params.get("password", ""),
            client_id=params.get("client_id", ""),
            client_secret=params.get("client_secret", ""),
            token_url=params.get("token_url", ""),
            private_key=params.get("private_key", ""),
        ))
        return connector

    elif system_type == "concur":
        from sap.concur import ConcurConnector
        connector = ConcurConnector()
        connector.connect(CloudConnectionParams(
            interface_policy=params.get("interface_policy") or "",
            base_url=params["base_url"],
            company_id=params.get("company_id", ""),
            auth_type="oauth2_client_credentials",
            client_id=params.get("client_id", ""),
            client_secret=params.get("client_secret", ""),
            token_url=params.get("token_url", ""),
        ))
        return connector

    elif system_type == "ariba":
        from sap.ariba import AribaConnector
        connector = AribaConnector()
        connector.connect(CloudConnectionParams(
            interface_policy=params.get("interface_policy") or "",
            base_url=params["base_url"],
            company_id=params.get("company_id", ""),
            auth_type="oauth2_client_credentials",
            client_id=params.get("client_id", ""),
            client_secret=params.get("client_secret", ""),
            token_url=params.get("token_url", ""),
            api_key=params.get("api_key", ""),
        ))
        return connector

    elif system_type in ("s4hana_cloud", "btp"):  # BTP: XSUAA token URL, same OAuth flow
        from sap.btp import BTPConnector
        from sap.s4hana_cloud import S4HanaCloudConnector
        connector = BTPConnector() if system_type == "btp" else S4HanaCloudConnector()
        connector.connect(CloudConnectionParams(
            interface_policy=params.get("interface_policy") or "",
            base_url=params["base_url"],
            company_id=params.get("company_id", ""),
            auth_type=params.get("auth_type") or "oauth2_client_credentials",
            client_id=params.get("client_id", ""),
            client_secret=params.get("client_secret", ""),
            token_url=params.get("token_url", ""),
        ))
        return connector

    elif system_type == "fieldglass":  # REST connector resource; token from the base URL unless given (sap/fieldglass.py)
        from sap.fieldglass import FieldglassConnector
        connector = FieldglassConnector()
        connector.connect(CloudConnectionParams(
            interface_policy=params.get("interface_policy") or "",
            base_url=params["base_url"], company_id=params.get("company_id", ""),
            auth_type="oauth2_client_credentials", client_id=params.get("client_id", ""),
            client_secret=params.get("client_secret", ""), token_url=params.get("token_url", ""),
            api_key=params.get("api_key", ""),
        ))
        return connector

    raise SAPConnectorError(f"No connector for system_type: {system_type}")


def connect_onprem_odata(params: dict):
    """The SAP Gateway OData V2 connector of an on-premise S/4HANA system (extraction_path "odata",
    sap/s4hana_onprem.py): the system's base URL, its SAP client as sap-client, and basic sign-in with the
    system's user and password unless OAuth client credentials are stored. Caller closes it."""
    from sap.s4hana_onprem import S4OnPremODataConnector

    if not params.get("base_url"):
        raise SAPConnectorError("The OData extraction path needs the Gateway's base URL on the system's connection "
                                "settings, for example https://s4host:44300.")
    auth = params.get("odata_auth") or "basic"
    connector = S4OnPremODataConnector(sap_client=params.get("client") or "",
                                       system_type=params.get("system_type") or "s4hana_onprem")
    connector.connect(CloudConnectionParams(
            interface_policy=params.get("interface_policy") or "",
        base_url=params["base_url"], company_id="", auth_type=auth,
        username=params.get("user", ""), password=params.get("password", ""),
        client_id=params.get("client_id", ""), client_secret=params.get("client_secret", ""),
        token_url=params.get("token_url", ""),
    ))
    return connector


@dataclass(frozen=True)
class DeltaRequest:
    """Re-read only what SAP's change documents say changed since ``since`` (YYYYMMDD), over
    the baseline version's tables. ``load_baseline(table, columns)`` returns those columns of the baseline's
    table with plain field names (``columns`` None: every column), or None when it has none (or not those columns, or no memory to hold them)."""
    since: str
    load_baseline: Callable[[str, Optional[list[str]]], Optional[pd.DataFrame]]
    # the previous extraction left row hashes: tables with a date-of-last-change field are read by that date
    # (api/services/delta_extraction.py)
    by_change_date: bool = False
    # the change documents _delta_keys read (plain field names), kept for the snapshot's CDHDR object
    # (api/services/snapshot_store.py); a list so the frozen request can collect them
    changedocs: list = field(default_factory=list, compare=False)
    # the CDPOS positions of those change documents (field names only), and whether the read stopped at its cap;
    # only filled when MERIDIAN_SOURCE_GUARD_FIELDS is on
    cdpos: list = field(default_factory=list, compare=False)
    cdpos_state: dict = field(default_factory=dict, compare=False)
    # SF: {entity set: watermark} the baseline's coverage left (delta_extraction.sf_watermarks)
    watermarks: dict = field(default_factory=dict, compare=False)


_SIGNALS = ("SIGTERM", "SIGINT", "SIGHUP")


def _install_close_on_signal(connector) -> dict:
    """Make SIGTERM/SIGINT close the SAP sessions before the process dies.

    ``connector.close()`` lives in a ``finally`` block, which a non-catchable SIGKILL never
    reaches and a default SIGTERM does not either (Python's default handler exits without
    unwinding). Dangling RFC sessions are counted by SAP against the user, so a stopped
    extraction could lock an otherwise healthy account.
    """
    import signal

    previous: dict = {}

    def _handler(signum, frame):
        try:
            connector.close()
        finally:
            signal.signal(signum, previous.get(signum, signal.SIG_DFL))
            previous.get("__raise__", lambda: None)()
            raise SystemExit(128 + signum)

    for name in _SIGNALS:
        sig = getattr(signal, name, None)
        if sig is None:
            continue
        try:
            previous[sig] = signal.getsignal(sig)
            signal.signal(sig, _handler)
        except (ValueError, OSError):
            pass  # not in the main thread: leave the default alone
    return previous


def _restore_signal_handlers(previous: dict) -> None:
    import signal
    for sig, prior in (previous or {}).items():
        if isinstance(sig, int) and prior is not None:
            try:
                signal.signal(sig, prior)
            except (ValueError, OSError):
                pass


def _log_duplicate_keys(table: str, df: pd.DataFrame, kcols: list[str]) -> None:
    """Log how many keys repeat, the key and differing column names, never key values or row content."""
    dups = df[df.duplicated(subset=kcols, keep=False)]
    logger.warning(f"extract: {table} {len(dups[kcols].drop_duplicates())} duplicate key(s) on {kcols}"
                   f" differ in {[c for c in dups.columns if dups[c].nunique(dropna=False) > 1]}")


class ConnectivityManager:
    """Manages all SAP system connections for a tenant."""

    def __init__(self, session: Session, tenant_id: str):
        self.session = session
        self.tenant_id = tenant_id
        self._drift_run: Optional[str] = None  # set while a sync records drift rows
        self._drift_rows = 0
        self.session.execute(text("SET app.tenant_id = :tid"), {"tid": str(tenant_id)})

    # -- Connection Building ---------------------------------------------------

    def _build_connection_params(self, system_row) -> dict:
        """Build connection params dict from a sap_systems DB row."""
        from api.services.credential_store import decrypt_password
        import os

        system_type = system_row.system_type
        params = {"system_type": system_type,
                  "interface_policy": getattr(system_row, "interface_policy", None) or ""}

        if system_type in ("ecc", "s4hana_onprem", "ewm"):
            encrypted = self._get_encrypted_password(str(system_row.id))
            params.update({
                "host": system_row.host,
                "client": system_row.client,
                "sysnr": system_row.sysnr,
                "user": system_row.username or os.getenv("SAP_RFC_USER", "RFC_USER"),
                "password": decrypt_password(self.tenant_id, encrypted) if encrypted else "",
            })
            params["extraction_path"] = getattr(system_row, "extraction_path", None) or ""
            params["read_function"] = getattr(system_row, "read_function", None) or ""
            params.update(rfc_route_params(system_row))
            if system_type in ("s4hana_onprem", "ecc"):  # the Gateway: OData extraction path, released views, ODP OData
                auth = getattr(system_row, "auth_type", None)
                params.update({"base_url": getattr(system_row, "base_url", None) or "",
                               "token_url": getattr(system_row, "token_url", None) or "",
                               "odata_auth": auth if auth in ("basic", "oauth2_client_credentials") else "basic"})
                if getattr(system_row, "client_id_encrypted", None):
                    params["client_id"] = decrypt_password(self.tenant_id, system_row.client_id_encrypted)
                if getattr(system_row, "client_secret_encrypted", None):
                    params["client_secret"] = decrypt_password(self.tenant_id, system_row.client_secret_encrypted)

        elif system_type in CLOUD_SYSTEM_TYPES:
            params.update({
                "base_url": system_row.base_url or "",
                "company_id": system_row.company_id or "",
                "auth_type": system_row.auth_type or "basic",
                "token_url": system_row.token_url or "",
            })
            if system_row.client_id_encrypted:
                params["client_id"] = decrypt_password(self.tenant_id, system_row.client_id_encrypted)
            if system_row.client_secret_encrypted:
                params["client_secret"] = decrypt_password(self.tenant_id, system_row.client_secret_encrypted)
            if system_row.api_key_encrypted:
                params["api_key"] = decrypt_password(self.tenant_id, system_row.api_key_encrypted)
            if getattr(system_row, "private_key_encrypted", None):  # SuccessFactors SAML bearer
                params["private_key"] = decrypt_password(self.tenant_id, system_row.private_key_encrypted)
            params["username"] = system_row.username or ""  # basic auth user, or the SAML API user id

            encrypted = self._get_encrypted_password(str(system_row.id))
            if encrypted:
                params["password"] = decrypt_password(self.tenant_id, encrypted)
                params["username"] = system_row.username or ""

        return params

    def _get_encrypted_password(self, system_id: str) -> Optional[str]:
        result = self.session.execute(
            text("SELECT encrypted_password FROM system_credentials WHERE system_id = :sid"),
            {"sid": system_id},
        )
        row = result.fetchone()
        return row[0] if row else None

    # -- Connector Dispatch ----------------------------------------------------

    def _get_connector(self, system_type: str, params: dict):
        """Return the correct connector instance for a system type."""
        return connect_sap_system(system_type, params)

    def _get_onprem_odata_connector(self, params: dict):
        """The Gateway OData connector of an on-premise S/4HANA system (extraction_path "odata")."""
        return connect_onprem_odata(params)

    # -- Extraction (rules-driven, per-table) -----------------------------------

    def extract(self, system_id: str, modules: list[str], max_rows: int = 0,
                scope: Optional[dict] = None,
                progress: Optional[Callable[[dict], None]] = None,
                sink: Optional[Callable[[str, pd.DataFrame, dict], None]] = None,
                delta: Optional[DeltaRequest] = None,
                history: Optional[str] = None,
                skip: Optional[dict[str, dict]] = None) -> tuple[dict[str, pd.DataFrame], list[dict]]:
        """Extract everything the rules of ``modules`` need from one system.

        ``skip`` maps a data table already staged by an earlier, failed run of the same version to its coverage
        entry (ABAP tables, and SF raw entity sets, with a ``sink``). The table is not read again: its entry is recorded with ``resumed``
        set. A table a later read filters by (needed_raw) is always read again, since its frame must be in memory.

        ``history="full"`` reads every record ever held, for loading into a new system: SF effective-dated
        entities from 1900-01-01 to 9999-12-31 keyed on their $metadata date key, the Foundation objects
        and picklists the tables link to, and, on ABAP, the CDHDR/CDPOS change documents of the read
        tables' object classes (archive only). None reads as today.

        Returns ``({TABLE: frame with TABLE.FIELD columns}, coverage)``. The
        coverage list says, per table, whether it was read live, how many rows,
        whether the transactional window truncated it, or why it failed —
        nothing is silently skipped. ``progress`` receives, after every page of
        every table, ``{table, tables_done, tables_total, rows_read, table_rows,
        percent, tables}`` — ``tables`` being one ``{table, status, rows,
        expected}`` snapshot per planned table (status queued, running, live,
        failed, …) so a caller can draw one bar per table and one overall.

        ``sink(table, frame, coverage_entry)`` receives every live ABAP data table
        as soon as it is read, and that table is then dropped instead of being
        returned in ``frames``: the caller stores one table at a time and the
        process never holds the whole system (18M-row MARC and MBEW together
        killed a 30 GiB worker). Configuration tables are always returned.

        ``delta`` reads CDHDR for the mapped change-document classes and re-reads only the
        changed keys of the tables those classes log, merged over the baseline. Every other
        table, and every table whose baseline is unusable or whose merged row count disagrees
        with SAP's, is read in full. An unreadable CDHDR reads everything in full.
        """
        import os

        from api.services.source_design import dictionary_for
        from sap.extraction_plan import (ABAP_SYSTEM_TYPES, PROCESS_EVENT_CLOUD_MODULES, choose_read_paths, column_has_data, pe_edges, refuse_wide, wide_columns,
                                         plan_modules, read_order, resolve_extraction_path, via_filters)

        system_row = self._load_system(system_id)
        system_type = system_row.system_type
        params = self._build_connection_params(system_row)
        try:
            path_setting = resolve_extraction_path(params.get("extraction_path"))
        except ValueError as e:
            logger.warning(f"extract {system_id}: {e}; reading with the table reader")
            path_setting = "table_reader"
        max_rows = max_rows or int(os.getenv("MERIDIAN_EXTRACT_MAX_ROWS", "5000000"))
        dictionary = dictionary_for(self.session, system_id, system_type)
        frames: dict[str, pd.DataFrame] = {}
        coverage: list[dict] = []
        # the clean-core interface policy decides before the extraction path (sap/extraction_plan.choose_read_paths)
        from sap.interface_register import resolve_policy
        from sap.odp_odata import configured as odp_odata_services
        policy = resolve_policy(params.get("interface_policy"))
        odp_services = odp_odata_services() if system_type in ABAP_SYSTEM_TYPES else {}
        # S/4HANA on premise through its Gateway's released OData APIs instead of RFC (sap/s4hana_onprem.py); under
        # the policy "released" the per-table released path below is used instead
        odata = path_setting == "odata" and system_type == "s4hana_onprem" and policy != "released"
        gateway, gateway_error = None, ""
        try:
            connector = self._get_onprem_odata_connector(params) if odata else self._get_connector(system_type, params)
            # the Gateway beside RFC: SAP's released successor views (S/4HANA, policy released or classic) and ODP
            # through OData (configured providers); a failure leaves those paths unavailable, with the reason
            if not odata and ((policy != "any" and system_type == "s4hana_onprem") or odp_services):
                try:
                    gateway = self._get_onprem_odata_connector(params)
                except SAPConnectorError as e:
                    gateway_error = str(e)[:200]
        finally:
            for key in ("password", "client_secret", "api_key", "private_key"):
                params.pop(key, None)
        try:
            if odata:
                frames, coverage = self._extract_s4hc(connector, modules, dictionary,
                                                      label="S/4HANA on premise OData")
                for c in coverage:
                    c["path"] = "odata"
                if progress:  # one line per table for the job, with the path it was read through
                    rows = [{"table": c["table"], "status": c["status"], "rows": c.get("rows", 0), "expected": None,
                             "path": "odata"} for c in coverage]
                    progress({"table": None, "tables_done": len(rows), "tables_total": len(rows), "rows_read": 0,
                              "table_rows": None, "percent": 99, "tables": rows})
            elif system_type in ABAP_SYSTEM_TYPES:
                # SAP dates/times are system-local: the freshness checks need the offset (sap/ddic_reader.py)
                from sap.ddic_reader import utc_offset_seconds
                self.sap_utc_offset_seconds = utc_offset_seconds(connector) if hasattr(connector, "call") else None
                # Read the fields of a rule the tenant re-enabled from the UI even though its
                # YAML ships enabled: false - otherwise it would evaluate with its columns
                # unread and report not_evaluable.
                from checks.overrides import load_overrides
                # self.session is None when the manager runs without a database (tests, and the
                # plan-only paths), in which case there are no tenant overrides to honour.
                _ov = (load_overrides(self.session) or {}) if self.session is not None else {}
                _reenabled = any((o or {}).get("enabled") for o in _ov.values())
                # Close the SAP sessions if this process is asked to stop. A killed extraction used
                # to leave its RFC sessions dangling, and SAP counts an uncleaned session against
                # the user - a hard kill of a running extraction is what locked the sandbox user
                # the second time. SIGKILL cannot be caught; SIGTERM/INT can, and this makes them
                # clean.
                _prev_handlers = _install_close_on_signal(connector)
                plans = plan_modules(modules, dictionary, scope, system_type=system_type,
                                     include_disabled=_reenabled)
                # fields this system's field-status customizing controls (checks/field_status_rules.py)
                from checks.field_status_rules import extra_fields, load_config, material_fields
                from sap.field_status_config import resolve_all, resolve_material
                fs_config = load_config(self.session, system_id)
                controlled = list(extra_fields(resolve_all(fs_config)).items()) + \
                    list(material_fields(resolve_material(fs_config, dictionary)).items())
                for tname, fs in controlled:
                    if tname in plans:
                        plans[tname].fields |= {f for f in fs if dictionary.field(tname, f) is not None}
                # fields a target workbook asked for and DD03L confirmed (workbook.learn_sap)
                for tname, plan in plans.items():
                    if tname in dictionary.tables:
                        plan.fields |= {f.name for f in dictionary.tables[tname].fields.values()
                                        if f.provenance == "workbook"}
                # ODP or the table reader, per table (sap/extraction_plan.py choose_read_paths)
                odp_ok = path_setting == "auto" and hasattr(connector, "odp_reader") and \
                    connector.odp_reader().available()
                from sap.odp_odata import ODPODataReader
                from sap.released_reads import ReleasedViews
                views = ReleasedViews(gateway) if system_type == "s4hana_onprem" and (gateway or gateway_error) else None
                if views is not None and gateway is None:  # the Gateway could not be set up: every table says why
                    views._sets, views.error = {}, f"the system's Gateway could not be reached: {gateway_error}"
                odp_reader = ODPODataReader(gateway, odp_services) if gateway is not None else None
                paths = choose_read_paths(plans, path_setting, system_type, odp_ok, policy=policy, views=views,
                                          odp_services=odp_services if odp_reader is not None else {})
                reader = getattr(connector, "read_function", None)
                raw: dict[str, pd.DataFrame] = {}
                # raw frames a later read filters by (via) or derives from (payroll); nothing else is kept
                needed_raw = {x for p in plans.values() for x in (p.via, *p.also_via, *p.split_by.values()) if x} \
                    | {"HRPY_RGDIR"}
                # reconciliation: an unfiltered read must return exactly SAP's own row count
                counts = connector.count_rows([t for t, p in plans.items() if not p.where and not p.via]) \
                    if hasattr(connector, "count_rows") else {}
                # evidence reads: a whole-table read too wide for the cell limit is refused up front (coverage not_read)
                refused = refuse_wide(plans, counts)
                base_max_rows = max_rows
                order = list(read_order(plans))
                delta_keys, delta_map = self._delta_keys(connector, dictionary, plans, delta, coverage) \
                    if delta else ({}, {})
                # ponytail: tables without a SAP row count (filtered reads) weigh 1000 rows
                weight = {tb: counts.get(tb) or 1000 for tb in order}
                total_weight, done_weight = sum(weight.values()) or 1, 0
                table_rows = {tb: {"table": tb, "status": "queued", "rows": 0, "expected": counts.get(tb),
                                   "path": paths[tb].path, **({"provider": paths[tb].odp} if paths[tb].odp else {})}
                              for tb in order}

                def report(table: Optional[str] = None, groups_done: int = 0, groups: int = 1, rows: int = 0) -> None:
                    if not progress:
                        return
                    for c in coverage:  # tables already read carry their final status and row count
                        if c["table"] in table_rows:
                            table_rows[c["table"]].update(status=c["status"], rows=c.get("rows", 0),
                                                       **({"detail": c["detail"]} if c.get("detail") else {}))
                    if table is not None and table_rows[table]["status"] == "queued":
                        table_rows[table].update(status="running", rows=rows)
                    elif table is not None and table_rows[table]["status"] == "running":
                        table_rows[table]["rows"] = rows
                    w = weight[table] if table else 0
                    within = (groups_done + min(1.0, rows / w)) / max(groups, 1) if table else 0
                    progress({"table": table, "tables_done": i, "tables_total": len(order),
                              "rows_read": rows, "table_rows": counts.get(table) if table else None,
                              "percent": min(99, int(100 * (done_weight + w * within) / total_weight)),
                              "tables": [dict(r) for r in table_rows.values()]})  # snapshots, not the live dicts

                i = 0
                report()  # the plan, before the first read
                for i, table in enumerate(order):
                    done_weight = sum(weight[x] for x in order[:i])
                    report(table)
                    plan = plans[table]
                    max_rows = plan.max_rows or base_max_rows  # CDPOS carries its own cap (MERIDIAN_EVIDENCE_MAX_CDPOS_ROWS)
                    if paths[table].path == "not_read":  # the policy allows no path for it (paths[table].reason)
                        coverage.append({"table": table, "status": "not_read", "purpose": plan.purpose, "rows": 0,
                                         "detail": paths[table].reason, **self._path_info(paths[table], reader)})
                        continue
                    if table in refused:
                        coverage.append({"table": table, "status": "not_read", "purpose": plan.purpose, "rows": 0,
                                         "detail": refused[table], "evidence": {"status": "not_read", "reason": refused[table]}})
                        continue
                    if skip and table in skip and sink is not None and plan.purpose == "data" \
                            and table not in needed_raw:
                        coverage.append({**skip[table], "table": table, "resumed": True})
                        logger.info(f"extract {system_id}: {table} already staged, not read again")
                        continue
                    t = dictionary.table(table)
                    cols = [c for c in plan.columns() if t is not None and c in t.fields]
                    def has_data(f: str, t: Any = t, table: str = table) -> bool:
                        return column_has_data(connector.read_table, table, t.fields[f])
                    rp = paths[table]
                    if rp.path == "table_reader":  # the column probe is an RFC read
                        cols, trimmed = wide_columns(cols, plan.object_fields, t, counts.get(table), has_data=has_data)
                    else:
                        trimmed = 0
                    if t is None or not cols:
                        coverage.append({"table": table, "status": "not_in_system", "purpose": plan.purpose})
                        continue
                    if table == PAYROLL_TABLE:  # payroll cluster: only through the customer's read-only function
                        df, entry = self._payroll_totals(connector, raw.get("HRPY_RGDIR"))
                        coverage.append(entry)
                        if df is not None:
                            raw[table] = df
                            frames[table] = df.rename(columns={c: f"{table}.{c}" for c in df.columns})
                        continue
                    logger.info(f"extract {system_id}: reading {table} ({len(cols)} fields)")
                    t0 = time.monotonic()
                    where = plan.where
                    delta_info: Optional[dict] = None
                    sliced: list[dict] = []
                    path_info = self._path_info(rp, reader)
                    # Too big to hold: hand the sink one key range at a time. Only plain reads whose
                    # rows nothing else in this run needs. A delta streams it too, in full, rather than merge it
                    # over the baseline in memory: the worker compares it with the baseline in DuckDB
                    # (delta_extraction.diff_columnar), so its delta path is not taken.
                    if (sink is not None and plan.purpose == "data" and table not in needed_raw
                            and rp.path == "table_reader" and not (plan.via or plan.slices or plan.wide_where)
                            and (counts.get(table) or 0) > STREAM_ROWS and t.keys
                            and hasattr(connector, "read_table_chunks")):
                        entry = {"table": table, "status": "running", "rows": 0, "purpose": plan.purpose,
                                 "partial": plan.partial, "columns_dropped": plan.columns_dropped,
                                 "modules": sorted(plan.modules),
                                 **({"columns_not_read": trimmed} if trimmed else {}),
                                 "window": where, "source_rows": counts[table], **path_info}
                        coverage.append(entry)
                        try:
                            sink(table, self._stream_table(
                                connector, table, cols, list(t.keys), where,
                                # streamed, so memory is bounded: read what SAP counted, with 2% headroom for rows added mid-read
                                max(max_rows, int((counts[table] or 0) * 1.02)) if not where else max_rows,
                                lambda g, n, rows: report(table, g, n, rows), entry, t0), entry)
                        except SAPConnectorError as e:
                            entry.update(status="failed", detail=str(e)[:300], complete=False,
                                         seconds=round(time.monotonic() - t0, 1))
                            logger.warning(f"extract {system_id}: {table} failed: {str(e)[:300]}")
                        continue
                    try:
                        if rp.path == "released_odata":  # SAP's released successor view (sap/released_reads.py)
                            assert views is not None
                            df, where = views.read(rp.released, cols, max_rows), None
                        elif rp.path == "odp_odata":  # ODP through OData (sap/odp_odata.py)
                            assert odp_reader is not None
                            df, odp_info = self._odp_odata_read(odp_reader, rp, cols, max_rows)
                            path_info.update(odp_info)
                            where = None
                        elif rp.path == "odp":
                            df, odp_info = self._odp_read(connector, rp, cols, max_rows,
                                                          lambda rows: report(table, 0, 1, rows))
                            path_info.update(odp_info)
                        else:
                            df = None
                        df, delta_info = self._delta_read(
                            connector, table, cols, list(t.keys), plan.where, delta, delta_keys, delta_map,
                            raw.get(plan.via) if plan.via else None, counts.get(table), max_rows,
                        ) if df is None and delta is not None and table in delta_map else (df, None)
                        if df is None and delta is not None and delta.by_change_date and not plan.via \
                                and not plan.slices:
                            df, delta_info = self._date_delta_read(connector, table, cols, list(t.keys), plan.where,
                                                                   delta, counts.get(table), max_rows)
                        if df is None and plan.via:
                            wheres = [w for parent in (plan.via, *plan.also_via)
                                      for w in via_filters(table, parent, raw.get(parent), extra_edges=pe_edges(),
                                                           in_field=plan.in_field, group_field=plan.group_field)]
                            parts = [connector.read_table_full(table, cols, list(t.keys) if plan.keys else [],
                                     where=" AND ".join(x for x in (w, plan.where) if x), max_rows=max_rows,
                                     on_progress=lambda g, n, rows: report(table, g, n, rows))
                                     for w in wheres]
                            df = pd.concat(parts, ignore_index=True) if parts else pd.DataFrame(columns=cols)
                        elif df is None and plan.slices:
                            plants = raw.get(next(iter(plan.split_by.values()), ""))
                            df, sliced = self._read_slices(connector, table, cols, list(t.keys) if plan.keys else [],
                                                           plan, plants, max_rows,
                                                           lambda g, n, rows: report(table, g, n, rows))
                        elif df is None:
                            df = connector.read_table_full(table, cols, list(t.keys), where=where,
                                                           max_rows=max_rows,
                                                           on_progress=lambda g, n, rows: report(table, g, n, rows))
                            if df.empty and plan.wide_where:
                                logger.info(f"extract {system_id}: {table} empty in default window, widening")
                                where = plan.wide_where
                                df = connector.read_table_full(table, cols, list(t.keys), where=where,
                                                               max_rows=max_rows,
                                                               on_progress=lambda g, n, rows: report(table, g, n, rows))
                    except SAPConnectorError as e:
                        coverage.append({"table": table, "status": "failed", "detail": str(e)[:300],
                                         "seconds": round(time.monotonic() - t0, 1), **path_info})
                        logger.warning(f"extract {system_id}: {table} failed: {str(e)[:300]}")
                        continue
                    # RFC_READ_TABLE pages without a sort order: pages can overlap. Repeated
                    # rows are dropped; a key that still repeats means the read is inconsistent.
                    df = df.drop_duplicates()
                    keys = [k for k in t.keys if k in df.columns]
                    dup_keys = int(df.duplicated(subset=keys).sum()) if keys else 0
                    if dup_keys:
                        _log_duplicate_keys(table, df, keys)
                    if table in needed_raw or sink is None:
                        raw[table] = df
                    entry = {"table": table, "status": "live", "rows": len(df), "purpose": plan.purpose,
                             "partial": plan.partial, "columns_dropped": plan.columns_dropped, "modules": sorted(plan.modules),
                             **({"columns_not_read": trimmed} if trimmed else {}),
                             "window": where if where and not where.startswith(tuple(
                                 f"{f} = " for f in ("DATBI", "BDATU", "INACT"))) else None,
                             "truncated": len(df) >= max_rows, "seconds": round(time.monotonic() - t0, 1)}
                    entry.update(path_info)
                    if plan.max_rows and entry["truncated"]:
                        entry["evidence"] = {"status": "partial", "rows": len(df),
                                             "reason": f"Read stopped at {plan.max_rows:,} rows (MERIDIAN_EVIDENCE_MAX_CDPOS_ROWS)."}
                    if table in counts:
                        entry["source_rows"] = counts[table]
                    entry["complete"] = self._is_complete(entry["truncated"], dup_keys, counts.get(table), len(df))
                    if dup_keys:
                        entry["duplicate_keys"] = dup_keys
                    if delta_info:
                        entry["delta"] = delta_info
                    if plan.slices:
                        entry["slices"] = len(plan.slices)
                        entry["window"] = plan.where
                        entry["truncated"] = bool(sliced)  # per-slice reads: the total is not capped by max_rows
                        entry["complete"] = self._is_complete(entry["truncated"], dup_keys, counts.get(table), len(df))
                    if sliced:
                        entry["truncated_slices"] = sliced
                        entry["complete"] = False
                    coverage.append(entry)
                    logger.info(f"extract {system_id}: {table} {len(df)} rows, complete={entry['complete']}")
                    framed = df.rename(columns={c: f"{table}.{c}" for c in df.columns})
                    del df
                    if sink is not None and plan.purpose == "data":
                        sink(table, framed, entry)
                    else:
                        frames[table] = framed
                i = len(order)
                report()  # final state of every table
                if history == "full":
                    self._change_document_archive(connector, dictionary, plans, coverage, frames, sink)
            elif set(modules) & set(PROCESS_EVENT_CLOUD_MODULES):
                frames, coverage = self._extract_process_cloud(connector, modules, system_type, scope)
            elif system_type == "successfactors":
                frames, coverage = self._extract_successfactors(connector, modules, dictionary, system_id, history, sink,
                                                                skip=skip, delta=delta)
            elif system_type == "s4hana_cloud":
                frames, coverage = self._extract_s4hc(connector, modules, dictionary)
            elif system_type in ("concur", "ariba"):
                frames, coverage = self._extract_rest(connector, modules, dictionary, system_type)
            elif system_type == "btp":
                frames, coverage = self._extract_mapped(connector, system_type, modules)
            else:
                coverage.append({"table": "*", "status": "no_rule_mapping",
                                 "detail": f"{system_type} data has no rule pack mapped yet; use upload or "
                                           f"the cross-system integration module"})
        finally:
            try:
                _restore_signal_handlers(_prev_handlers)
            except Exception:
                pass
            # SF: the calls this extract drew on the tenant's API budget and the seconds it waited (KBA 3792944)
            if isinstance(usage := getattr(connector, "rate_usage", None), dict):
                self.sf_rate_usage = usage
            connector.close()
            if gateway is not None:
                gateway.close()
        coverage.extend(self._preview_coverage(system_type, modules))
        return frames, coverage

    def _stream_table(self, connector: "RFCConnector", table: str, cols: list[str], keys: list[str],
                      where: Optional[str], max_rows: int, on_progress: Callable[[int, int, int], None],
                      entry: dict, t0: float) -> Iterator[pd.DataFrame]:
        """``read_table_chunks`` as the sink's frames; completes ``entry`` after the last one."""
        dup_keys = 0
        for df in connector.read_table_chunks(table, cols, keys, where=where, max_rows=max_rows,
                                              on_progress=on_progress):
            df = df.drop_duplicates()
            kcols = [k for k in keys if k in df.columns]
            n_dup = int(df.duplicated(subset=kcols).sum()) if kcols else 0
            if n_dup and dup_keys < 20:
                _log_duplicate_keys(table, df, kcols)
            dup_keys += n_dup
            entry["rows"] += len(df)
            yield df.rename(columns={c: f"{table}.{c}" for c in df.columns})
        truncated = bool(max_rows) and entry["rows"] >= max_rows
        entry.update(status="live", truncated=truncated, seconds=round(time.monotonic() - t0, 1),
                     complete=self._is_complete(truncated, dup_keys, entry["source_rows"], entry["rows"]))
        if dup_keys:
            entry["duplicate_keys"] = dup_keys
        logger.info(f"extract: {table} {entry['rows']} rows streamed, complete={entry['complete']}")

    @staticmethod
    def _path_info(rp, reader: Optional[str]) -> dict:
        """The coverage fields that say how a table was read: the path, the SAP interface it went through and that
        interface's state in SAP's files, the table's own state and successor, and what the path could not deliver."""
        from sap.interface_register import describe_read

        info: dict = {"path": rp.path}
        if rp.path == "odp":
            info.update(odp_provider=rp.odp, odp_context=rp.context)
        elif rp.path == "odp_odata":
            info.update(odp_provider=rp.odp, odp_context=rp.context)
        elif rp.path == "released_odata":
            res = rp.released
            info.update(view=res.view, entity_set=res.entity_set)
            if res.unverified:
                info["elements_not_confirmed"] = list(res.unverified)
        elif rp.path == "table_reader" and isinstance(reader, str) and reader:
            info["reader"] = reader
        info.update(describe_read(rp.path, rp.table, reader if isinstance(reader, str) else ""))
        if rp.unavailable:
            info["fields_not_carried" if rp.path in ("released_odata", "odp_odata") else "odp_unavailable_fields"] = \
                list(rp.unavailable)
        if rp.reason and rp.path != "not_read":
            info["odp_fallback"] = rp.reason
        if rp.successor_unavailable:
            info["successor_unavailable"] = rp.successor_unavailable
        if rp.filter_not_applied:
            info["filter_not_applied"] = True
        return info

    @staticmethod
    def _odp_odata_read(reader, rp, cols: list[str], max_rows: int) -> tuple[pd.DataFrame, dict]:
        """One table through its ODP provider's OData service (sap/odp_odata.py), as the table reader's frame."""
        from sap.odp_mapping import mapping, to_table_frame

        m = mapping(rp.odp, rp.context)
        wanted = [m.fields[c] for c in cols if c in m.fields]
        r = reader.read(m.odp, wanted, max_rows=max_rows)
        df, missing = to_table_frame(r.frame, m, cols)
        info: dict = {"odp_pages": r.pages, "odp_delta_link": bool(r.delta_link)}
        if missing:
            info["fields_not_carried"] = sorted(set(missing) | set(info.get("fields_not_carried", [])))
        return df, info

    @staticmethod
    def _odp_read(connector, rp, cols: list[str], max_rows: int,
                  on_rows: Callable[[int], None]) -> tuple[pd.DataFrame, dict]:
        """One table through its ODP provider (sap/odp.py), as the table reader's frame. Fields the provider does not
        deliver on this system are left out and listed in ``odp_unavailable_fields``."""
        from sap.odp_mapping import mapping, to_table_frame

        m = mapping(rp.odp, rp.context)
        wanted = [m.fields[c] for c in cols if c in m.fields]
        r = connector.odp_reader().read(m.context, m.odp, wanted=wanted, max_rows=max_rows,
                                        on_package=lambda packages, rows: on_rows(rows))
        df, missing = to_table_frame(r.frame, m, cols)
        info: dict = {"odp_packages": r.packages}
        if missing:
            info["odp_unavailable_fields"] = missing
        if m.confirm:
            info["odp_confirm"] = True
        return df, info

    @staticmethod
    def _preview_coverage(system_type: str, modules: list[str]) -> list[dict]:
        """One ``preview`` entry in the extraction log per unverified registry source of ``modules``.

        Such a source (sap/extraction_registry.py, ``status="preview"``) is never counted as a
        verified read: the log names it with its reason so a gap in the module is visible, and a
        warning is written for whoever reads the worker log."""
        entries = []
        for p in (p for m in dict.fromkeys(modules) for p in preview_sources(system_type, m)):
            logger.warning("Preview source %s of %s on %s: source name not yet verified against SAP; "
                           "extraction may fail. %s", p["source"], p["module"], system_type, p["reason"])
            entries.append({"table": p["source"], "status": "preview", "entity": p["source"],
                            "module": p["module"],
                            "detail": f"Source name not yet verified against SAP; extraction may fail. {p['reason']}"})
        return entries

    @staticmethod
    def _is_complete(truncated: bool, dup_keys: object, source_rows: Optional[int], n: int) -> bool:
        return not truncated and not dup_keys and (source_rows is None or source_rows == n)

    @staticmethod
    def _read_slices(connector: Any, table: str, cols: list[str], keys: list[str], plan: "TablePlan", plants: Optional[pd.DataFrame],
                     max_rows: int, on_progress: Callable[[int, int, int], None]) -> tuple[pd.DataFrame, list[dict]]:
        """Read ``plan.slices`` one at a time (spec §1.1).

        With ``plan.max_slice_rows`` (MATDOC) no read returns more than max_slice_rows + 1 rows. A full slice is
        re-read once per ``split_by`` value (plant), a full plant-month once per day, and a full plant-day
        keeps its first max_slice_rows rows and is reported in the returned truncation list."""
        from sap.extraction_plan import day_slices
        from sap.rfc import _literal

        parts: list[pd.DataFrame] = []
        truncated: list[dict] = []
        limit = plan.max_slice_rows

        def read(where: str, cap: int) -> pd.DataFrame:
            return connector.read_table_full(table, cols, keys, where=where, max_rows=cap, on_progress=on_progress)

        for s in plan.slices:
            if not limit:
                df = read(s, max_rows)
                if len(df) >= max_rows:
                    truncated.append({"slice": s, "plant": None, "day": None})
                parts.append(df)
                continue
            df = read(s, limit + 1)
            if len(df) <= limit:
                parts.append(df)
                continue
            # ponytail: one split field (WERKS); a second split_by entry is ignored until a table needs it
            split = next(iter(plan.split_by), None)
            values = sorted({str(v).strip() for v in plants[split]} - {""}) \
                if split and plants is not None and split in plants.columns else []
            if not values:
                parts.append(df.head(limit))
                truncated.append({"slice": s, "plant": None, "day": None})
                continue
            for v in values:
                ws = f"{s} AND {split} = {_literal(v)}"
                dv = read(ws, limit + 1)
                if len(dv) <= limit:
                    parts.append(dv)
                    continue
                for d in day_slices(ws):
                    dd = read(d, limit + 1)
                    if len(dd) > limit:
                        dd = dd.head(limit)
                        truncated.append({"slice": s, "plant": v, "day": d.split("'")[1][:8]})
                    parts.append(dd)
        return (pd.concat(parts, ignore_index=True) if parts else pd.DataFrame(columns=cols)), truncated

    @staticmethod
    def _extract_process_cloud(connector, modules: list[str], system_type: str,
                               scope: Optional[dict]) -> tuple[dict[str, pd.DataFrame], list[dict]]:
        """Process-event entity sets of SuccessFactors / Ariba / Concur (sap/extraction_registry.py).
        Frames are keyed by entity name with ``NAME.field`` columns."""
        from sap.extraction_registry import process_event_targets

        frames: dict[str, pd.DataFrame] = {}
        coverage: list[dict] = []
        for m in modules:
            for name, target in process_event_targets(system_type, m, (scope or {}).get("date_from")):
                kwargs = {"from_date": target.from_date} if target.from_date else {}
                try:
                    df = connector.read_entity_set(target.source, select=target.fields, filter_expr=target.filter,
                                                   **kwargs)
                except Exception as e:  # one failed entity set is reported, the others still read
                    coverage.append({"table": name, "status": "failed", "detail": str(e)[:300], "modules": [m]})
                    continue
                if target.rename_map:  # API property -> the builder's column name (extraction_registry._PE_NAMES)
                    df = df.rename(columns=target.rename_map)
                frames[name] = df.rename(columns={c: f"{name}.{c}" for c in df.columns})
                coverage.append({"table": name, "status": "live", "rows": len(df), "modules": [m],
                                 "purpose": "data", "window": target.filter or target.from_date})
        return frames, coverage

    @staticmethod
    def _read_cdpos(connector, dictionary, all_docs: pd.DataFrame, delta: DeltaRequest) -> None:
        """Field detail for the source edit guard. A failure is logged and never fails the extraction."""
        from api.config import settings
        if not settings.source_guard_fields:
            return
        from sap.change_documents import read_cdpos
        try:
            df, partial = read_cdpos(connector, dictionary, all_docs, settings.source_guard_cdpos_max_rows)
        except Exception as e:
            logger.warning("CDPOS read failed, the guard runs without field detail: %s", e)
            return
        if df is not None:
            delta.cdpos.append(df)
            delta.cdpos_state["partial"] = partial

    @staticmethod
    def _delta_keys(connector, dictionary, plans: dict, delta: DeltaRequest,
                    coverage: list[dict]) -> tuple[dict[str, set[str]], dict[str, tuple[str, str]]]:
        """Changed object ids per class since ``delta.since`` (from CDHDR), and the planned tables
        those classes cover. If CDHDR is missing or cannot be read (for example, not authorised),
        returns nothing, so every table is read in full."""
        from sap.change_documents import cdhdr_fields, cdhdr_where, changed_keys, delta_tables

        covered = delta_tables(plans, dictionary)
        t = dictionary.table("CDHDR")
        if not covered or t is None:
            coverage.append({"table": "CDHDR:delta", "purpose": "delta", "status": "delta_fallback",
                             "detail": "CDHDR not in this system" if t is None else "no planned table has change documents"})
            return {}, {}
        classes = sorted({c for c, _ in covered.values()})
        try:
            read = [connector.read_table_full("CDHDR", cdhdr_fields(t), list(t.keys),
                                              where=cdhdr_where(c, delta.since)) for c in classes]
        except SAPConnectorError as e:
            coverage.append({"table": "CDHDR:delta", "purpose": "delta", "status": "delta_fallback",
                             "detail": str(e)[:300]})
            return {}, {}
        all_docs = pd.concat(read, ignore_index=True)
        delta.changedocs.append(all_docs)
        ConnectivityManager._read_cdpos(connector, dictionary, all_docs, delta)
        changed = changed_keys(all_docs)
        coverage.append({"table": "CDHDR:delta", "purpose": "delta", "status": "delta", "since": delta.since,
                         "changed": {c: len(changed[c]) for c in classes}})
        return changed, covered

    @staticmethod
    def _delta_read(connector, table: str, cols: list[str], keys: list[str], where: Optional[str],
                    delta: DeltaRequest, changed: dict[str, set[str]], covered: dict[str, tuple[str, str]],
                    parent: Optional[pd.DataFrame], expected: Optional[int],
                    max_rows: int) -> tuple[Optional[pd.DataFrame], Optional[dict]]:
        """``table`` as the baseline plus its re-read changed keys, or (None, None) when it must be
        read in full: there is no usable baseline (missing, other columns), or the merged rows
        disagree with SAP's row count (records archived or deleted without a change document)."""
        from sap.change_documents import merge_delta
        from sap.extraction_plan import in_lists

        cls, key = covered[table]
        baseline = delta.load_baseline(table, cols)
        if baseline is None or not set(cols) <= set(baseline.columns):
            return None, None
        ids = changed.get(cls, set())
        if parent is not None and key in parent.columns:  # a child read via its parent: only parents still read
            ids = ids & set(parent[key].astype(str).str.strip())
        parts = [connector.read_table_full(table, cols, keys, where=" AND ".join(x for x in (w, where) if x),
                                           max_rows=max_rows) for w in in_lists(key, ids)]
        fresh = pd.concat(parts, ignore_index=True) if parts else pd.DataFrame(columns=cols)
        df = merge_delta(baseline[cols], fresh[cols], key, changed.get(cls, set()))
        if parent is not None and key in parent.columns:  # children of parents that are gone
            df = df[df[key].astype(str).str.strip().isin(set(parent[key].astype(str).str.strip()))]
        if expected is not None and expected != len(df):
            return None, None
        return df, {"since": delta.since, "key": key, "changed": len(ids), "reread": len(fresh)}

    @staticmethod
    def _date_delta_read(connector, table: str, cols: list[str], keys: list[str], where: Optional[str],
                         delta: DeltaRequest, expected: Optional[int],
                         max_rows: int) -> tuple[Optional[pd.DataFrame], Optional[dict]]:
        """``table`` as the baseline merged with the rows changed since ``delta.since`` by the table's
        date-of-last-change field, or (None, None) to read it in full: no such field among the read columns, no
        usable baseline, or a merged count that disagrees with SAP's (records deleted leave no change date)."""
        from api.services.delta_extraction import change_date_where, merge_by_key
        from sap.data_dictionary import get_change_date_field

        field = get_change_date_field(table)
        if not field or field not in cols:
            return None, None
        baseline = delta.load_baseline(table, cols)
        if baseline is None or not set(cols) <= set(baseline.columns):
            return None, None
        fresh = connector.read_table_full(table, cols, keys, where=" AND ".join(
            x for x in (change_date_where(field, delta.since), where) if x), max_rows=max_rows)
        df = merge_by_key(baseline[cols], fresh[cols] if len(fresh) else pd.DataFrame(columns=cols),
                          [k for k in keys if k in cols])
        if expected is not None and expected != len(df):
            return None, None
        return df, {"since": delta.since, "field": field, "mode": "change_date", "reread": len(fresh)}

    def read_rows(self, system_id: str, table: str, fields: list[str], wheres: list[str]) -> pd.DataFrame:
        """Rows of one ABAP table, one read-only RFC read per WHERE clause (for example, key IN-lists
        from ``in_lists``). No clause means no read. Raises SAPConnectorError if the system or
        table cannot be read."""
        from api.services.source_design import dictionary_for
        from sap.extraction_plan import ABAP_SYSTEM_TYPES

        if not wheres:
            return pd.DataFrame(columns=fields)
        row = self._load_system(system_id)
        if row.system_type not in ABAP_SYSTEM_TYPES:
            raise SAPConnectorError(f"{row.system_type} systems have no change documents over RFC")
        t = dictionary_for(self.session, system_id, row.system_type).table(table)
        if t is None:
            raise SAPConnectorError(f"{table} is not in this system")
        params = self._build_connection_params(row)
        try:
            connector = self._get_connector(row.system_type, params)
        finally:
            for key in ("password", "client_secret", "api_key", "private_key"):
                params.pop(key, None)
        try:
            parts = [connector.read_table_full(table, fields, list(t.keys), where=w) for w in wheres]
        finally:
            connector.close()
        return pd.concat(parts, ignore_index=True)[fields]

    def dd03l_fields(self, system_id: str, tables: set[str], fields: set[str]) -> set[tuple[str, str]]:
        """The (table, field) pairs this ABAP system's DD03L holds among tables x fields, cached per system.
        Raises SAPConnectorError if the system cannot be read."""
        from sap.ddic_reader import known_fields

        def connect():
            row = self._load_system(system_id)
            params = self._build_connection_params(row)
            try:
                return self._get_connector(row.system_type, params)
            finally:
                for key in ("password", "client_secret", "api_key", "private_key"):
                    params.pop(key, None)

        return known_fields(system_id, tables, fields, connect)

    def add_ddic_tables(self, system_id: str, tables: set[str]) -> list[str]:
        """Read these tables' definitions from the system's DDIC into its latest snapshot, so the dictionary and the
        next extraction know them. A workbook column on a table Meridian does not ship adds the table this way.
        Returns the tables added. Raises SAPConnectorError if the system cannot be read."""
        from api.services.source_design import latest_snapshot_id, store_snapshot
        from sap.ddic_reader import read_tables

        if not tables:
            return []
        row = self._load_system(system_id)
        params = self._build_connection_params(row)
        try:
            conn = self._get_connector(row.system_type, params)
        finally:
            for key in ("password", "client_secret", "api_key", "private_key"):
                params.pop(key, None)
        try:
            out, _ = read_tables(conn, sorted(tables))
        finally:
            conn.close()
        if not out:
            return []
        snap = latest_snapshot_id(self.session, system_id)
        if snap is None:
            snap = str(uuid.uuid4())
            self.session.execute(text(
                "INSERT INTO ddic_snapshots (id, tenant_id, system_id, status, source, completed_at) "
                "VALUES (:id, :tid, :sid, 'partial', 'workbook', now())"),
                {"id": snap, "tid": str(self.tenant_id), "sid": system_id})
        store_snapshot(self.session, str(self.tenant_id), system_id, snap, {"tables": out})
        return sorted(out)

    @staticmethod
    def _payroll_totals(connector, rgdir: Optional[pd.DataFrame]) -> tuple[Optional[pd.DataFrame], dict]:
        """ZMERIDIAN_PAYRT for the extracted payroll results, or why it is not available."""
        entry = {"table": PAYROLL_TABLE, "purpose": "data"}
        if not hasattr(connector, "payroll_totals"):
            return None, {**entry, "status": "not_in_system"}
        if rgdir is None or not len(rgdir):
            return None, {**entry, "status": "live", "rows": 0, "complete": True}
        keys = sorted({(str(p).strip(), str(q).strip()) for p, q in zip(rgdir["PERNR"], rgdir["SEQNR"])})
        try:
            df, skipped = connector.payroll_totals(keys)
        except SAPConnectorError as e:
            if "FU_NOT_FOUND" in str(e) or PAYROLL_FUNCTION in str(e):
                return None, {**entry, "status": "not_installed",
                              "detail": f"{PAYROLL_FUNCTION} is not installed: payroll amounts are not checked "
                                        "(see docs/payroll-rfc.md)"}
            return None, {**entry, "status": "failed", "detail": str(e)[:300]}
        # a result the RFC user may not read is a gap in the data, not a clean result
        return df, {**entry, "status": "live", "rows": len(df), "results": len(keys), "unauthorised": skipped,
                    "complete": skipped == 0}

    @staticmethod
    def _extract_mapped(connector, system_type: str, modules: list[str]) -> tuple[dict[str, pd.DataFrame], list[dict]]:
        """Read the registry's entity sets and land them as the ECC tables the rules read.

        Each target's rename_map is ``{OData property: "TABLE.FIELD"}``; values are
        normalised to RFC shape (flags 'X'/'', dates YYYYMMDD). A property the
        service did not return is listed in ``unavailable_fields``, never filled in.
        """
        from sap.btp import ecc_value

        frames: dict[str, pd.DataFrame] = {}
        coverage: list[dict] = []
        for module in modules:
            for target in get_extraction_targets(system_type, module, include_config=False):
                table = next(iter(target.rename_map.values())).split(".", 1)[0]
                try:
                    df = connector.read_entity_set(target.source, select=target.fields or None)
                except SAPConnectorError as e:
                    coverage.append({"table": table, "status": "failed", "entity": target.source,
                                     "detail": str(e)[:300]})
                    continue
                # an empty entity set has no columns: that is zero rows, not missing fields
                got = [p for p in target.rename_map if p in df.columns] if len(df) else list(target.rename_map)
                if not got:
                    coverage.append({"table": table, "status": "not_in_system", "entity": target.source})
                    continue
                df = df.reindex(columns=got).rename(columns=target.rename_map).map(ecc_value).drop_duplicates()
                frames[table] = df.reset_index(drop=True)
                coverage.append({"table": table, "status": "live", "rows": len(df), "purpose": "data",
                                 "entity": target.source, "complete": True,
                                 "unavailable_fields": sorted(set(target.rename_map) - set(got))})
        if not coverage:
            coverage.append({"table": "*", "status": "no_rule_mapping",
                             "detail": f"no {system_type} entity mapping for {', '.join(modules)}"})
        return frames, coverage

    def _extract_successfactors(self, connector, modules, dictionary, system_id, history=None, sink=None, skip=None,
                                delta=None):
        """Assemble SF canonical tables from their source entities (see canonical/successfactors.yaml).
        ``history="full"``: see ``extract``. ``delta`` applies to the raw entity sets (``_sf_every_entity_set``);
        the canonical tables are read in full."""
        from checks.frames import tables_of
        from checks.runner import _find_module_yaml, extract_target_columns, rule_columns
        from api.services.source_design import latest_snapshot_id, load_overlay
        import yaml as _yaml

        wanted: set[str] = set()
        null_rules: dict[str, str] = {}  # TABLE.FIELD: the null_check rule on it, for the locale coverage matrix
        for m in modules:
            try:
                for r in _yaml.safe_load(_find_module_yaml(m).read_text()).get("rules", []):
                    wanted |= set(tables_of(rule_columns(r) + extract_target_columns(r)))
                    if r.get("check_class") == "null_check" and r.get("field"):
                        null_rules.setdefault(str(r["field"]).upper(), r["id"])
            except FileNotFoundError:
                continue
        # each flagged record's country, currency and active state (checks/record_context.py)
        from checks.record_context import SF_CONTEXT_TABLES
        if wanted:
            wanted |= {t for t in SF_CONTEXT_TABLES if dictionary.table(t) is not None}
        # A table carrying fields learned from a target workbook is read even when no rule needs it.
        self._sf_edmx = None  # whole-service $metadata, read once per extraction when a family needs it
        ov = self._sf_scope(connector, system_id)  # this system's corrections (api/services/source_overrides.py)
        wanted |= {t.name for t in dictionary.tables.values()
                   if any(f.provenance == "workbook" for f in t.fields.values())}
        full = history == "full"
        if full:
            # every SF canonical table, so each effective-dated entity's history comes along (FO, picklist users)
            wanted |= {t.name for t in dictionary.tables.values()
                       if t.provenance.startswith("canonical:successfactors")}
            self._sf_family(connector, "")  # the service $metadata: every entity's key properties
        # first step: what the tenant serves, refuses and has switched off. Always probed afresh (force): its $count
        # per set is what each read set's completeness is measured against, and a cached count up to a day old
        # would mark a set that grew or shrank since as short or over-read. A fresh run refreshes the cache.
        self._sf_preflight(connector, force=True)
        generated = self._sf_generate_tables(dictionary, system_id)
        self.sf_file_content = self._sf_file_setting(system_id)
        # an org code (company, division, department, location, cost centre, pay group, ...) comes with its FO
        # object, so its name, description and parent links are extracted with it (SAP: ORG_CONTEXT)
        from sap.successfactors import org_context_tables
        wanted = org_context_tables(dictionary, wanted)
        snap = latest_snapshot_id(self.session, system_id)
        live = load_overlay(self.session, snap)[0] if snap else {}
        frames, coverage = {}, []
        models: dict[str, tuple[set[str], dict[str, set[str] | None]] | str | None] = {}  # per entity, this extraction
        options: dict[str, dict[str, str]] = {}
        records: list[dict] = []
        if self.session is not None and system_id:
            from sqlalchemy import text as _text
            row = self.session.execute(_text("SELECT config_data FROM config_snapshots WHERE system_id = :s "
                                             "AND config_table = 'PICKLIST_OPTION'"), {"s": str(system_id)}).first()
            records = (row[0] if row else None) or []
            for o in records:
                if str(o.get("optionId") or ""):
                    options.setdefault(o["picklist"], {})[str(o["optionId"])] = o["externalCode"]
        options[""] = unique_option_codes(options)
        sources: dict[str, list[tuple[str, str, str, str | None]]] = {}  # table: (column, entity, property, picklist)
        for table in sorted(wanted):
            t = dictionary.table(table)
            if t is None or not t.provenance.startswith("canonical:successfactors"):
                continue
            # the snapshot's verdict counts only when this extraction cannot read $metadata itself:
            # the resolver finds a property the snapshot looked up under another spelling
            snap_unavailable = {f["name"] for f in (live.get(table) or {}).get("fields", []) if f.get("available") is False}
            unavailable: set[str] = set()
            by_entity: dict[str, dict[str, list[str]]] = {}
            excluded = False  # a source set of this table is excluded on this system
            from api.services.source_overrides import resolve_source
            from sap.successfactors import (FULL_HISTORY, binary_properties, entity_keys, entity_model, history_props,
                                            resolve_property)
            for f in t.fields.values():
                # A tenant's API surface differs from the canonical map: entity sets can be
                # suffixed per tenant and spellings vary. The override for this system wins,
                # so a correction belongs to the customer it was found on instead of to the
                # shared dictionary. Without this the rule reading the field is silently not
                # evaluated.
                src = resolve_source("successfactors", ov, table, f.name, f.source)
                ent, _, prop = (src or "").partition(".")
                prop, _, note = prop.partition(" ")
                if ent in ov.excluded_sets:
                    excluded = True
                    continue
                if not ent[:1].isupper() or not prop or "<" in ent:
                    continue
                sources.setdefault(table, []).append((f"{table}.{f.name}", ent, prop, f.picklist))
                # "(related person)": read the entity for the relationship's related person, not the employee
                key = f"{ent}{RELATED}" if "related person" in note else ent
                by_entity.setdefault(key, {}).setdefault(prop, []).append(f.name)
            if not by_entity:
                from api.services.sf_config_upload import KINDS as _CONFIG_KINDS
                kind = next((k for k, v in _CONFIG_KINDS.items() if v[0] == table), None)
                coverage.append({"table": table, "status": "excluded",
                                 "detail": "every source set is excluded on this system"} if excluded else
                                {"table": table, "status": "upload_required", **(
                    {"detail": "configuration no OData set serves: upload it under SuccessFactors configuration",
                     "upload_kind": kind} if kind else
                    {"detail": "source is not an SF OData entity (e.g. payroll export)"})})
                continue
            # effective-dated entities return only today's record unless fromDate is given
            # A table keyed on a start or effective date is a history table: the entity feeding that date
            # is read with every record. Other entities in the table stay current and join first row per key.
            all_records = "all records" in (t.note or "")
            date_keys = set(t.keys) & {"START_DATE", "EFFECTIVE_DATE", "EFFECTIVE_START_DATE"}
            merged = None
            absent: list[str] = []
            absent_keys: set[str] = set()
            failed = refused = False
            def model_of(ent: str):
                if ent not in models:
                    # a family member is described by the whole-service $metadata already read for the family
                    models[ent] = ((entity_model(self._sf_edmx, ent) or f"{ent} not in tenant $metadata")
                                   if self._sf_edmx else self._sf_entity_model(connector, ent))
                return models[ent]

            def dated_props(ent: str, props: dict[str, list[str]]) -> list[str]:
                """History mode: the effective-date key (+ seqNumber) of ``ent``, from its $metadata keys."""
                if not full or isinstance(model_of(ent), str):
                    return []
                model = models[ent]
                keys = entity_keys(self._sf_edmx, ent) if self._sf_edmx else None
                return history_props(keys, model[0] if isinstance(model, tuple) else set(props))

            def read_one(ent: str, props: dict[str, list[str]], related: bool, secondary: bool):
                """One entity set as table columns: (frame or None, names it cannot give, status)."""
                model = model_of(ent)
                every = {n for names in props.values() for n in names}
                if isinstance(model, str):  # the tenant does not have this entity
                    return None, every, ("not_in_system", model)
                # $select only what the tenant's entity has, in its own spelling; "nav.prop" is
                # "nav/prop" + $expand=nav. A name the schema does not hold is reported, never guessed.
                sel: dict[str, str] = {}
                missing: set[str] = set()
                for prop, names in props.items():
                    if model is None:
                        if set(names) & snap_unavailable:
                            missing |= set(names)
                        else:
                            sel[prop] = prop.replace(".", "/")
                        continue
                    hit = resolve_property(prop, model[0], model[1], ent)
                    if hit:
                        sel[prop] = hit.replace(".", "/")
                    else:
                        missing |= set(names)
                if not sel:
                    return None, missing, None
                # every other property the tenant's entity holds comes along under its own name, so all source
                # data reaches cleansing and the target load, not only what the dictionary maps.
                # Files (Edm.Binary) are not fields.
                binary = binary_properties(self._sf_edmx).get(ent, set()) if self._sf_edmx else set()
                taken = set(sel.values())
                sel |= {f"+{p}": p for p in sorted(model[0]) if p not in taken | binary and "password" not in p.lower()} if model is not None else {}
                base = any(set(props.get(p, ())) & date_keys for p in sel)
                # a secondary entity of a history table is read with its own history too, so each history row
                # takes the values in force on its date (as-of join below)
                asof = bool(date_keys) and not base and model is not None and "startDate" in model[0]
                history = {"from_date": "1900-01-01"} if all_records or base or asof else {}
                hprops = dated_props(ent, props)
                if hprops:  # full history: every record ever held, its date key always read
                    history, asof = FULL_HISTORY, "startDate" in hprops and not base
                # an effective-dated secondary entity of a current-only table (EmpJob in EMPEMPLOYMENT) is read with
                # every record, so a key with none in force today (a future hire) joins its earliest future record.
                # startDate + seqNumber marks job-style effective dating; EmployeeTime and the like carry startDate only.
                pending = (secondary and not date_keys and not hprops and model is not None
                           and {"startDate", "seqNumber"} <= set(model[0]))
                if pending:
                    history = {"from_date": "1900-01-01"}
                # merge keys only when several entities feed the table (FO objects and Position carry neither)
                join = [p for p in ("userId", "personIdExternal") if p not in props
                        and (model is None or p in model[0])] if len(by_entity) > 1 else []
                try:
                    # a property in $metadata can still be "not viewable" to the API user: SF names the
                    # first such property in its 400, so drop it (unavailable) and read again
                    while True:
                        expand = sorted({p.split("/")[0] for p in sel.values() if "/" in p})
                        # a to-many locale navigation is read in the record's own default language
                        lang = {s for nav in expand if model is not None and "defaultLanguage" in model[0]
                                and "locale" in (model[1].get(nav) or ()) for s in (f"{nav}/locale", "defaultLanguage")}
                        try:
                            df = connector.read_entity_set(
                                ent, select=sorted(set(sel.values()) | set(join) | lang | set(hprops)
                                                   | ({"startDate"} if asof or pending else set())),
                                **history,
                                **({"expand": expand} if expand else {}))
                            break
                        except Exception as e:
                            bad = _bad_property(e, ent)
                            if bad in join:
                                # a merge key the API user cannot view (e.g. PerPerson/userId) — merge on
                                # the remaining key instead of failing the whole entity
                                join.remove(bad)
                                continue
                            drop = [p for p, path in sel.items() if path == bad]
                            if not drop or len(sel) == len(drop):
                                raise
                            for p in drop:
                                missing |= set(props.get(p, ()))
                                del sel[p]
                except Exception as e:
                    if _not_found(e):
                        return None, every, ("not_in_system", str(e)[:300])
                    # SF's own code decides: a permission gap, a feature switched off, a key-only set; not a failure
                    from sap.sf_preflight import refusal
                    if (why := refusal(e)[0]) in ("not_permitted", "feature_off", "key_read_only"):
                        return None, every, (why, str(e)[:300])
                    return None, every, ("failed", str(e)[:300])
                out = pd.DataFrame(index=df.index)
                for prop, names in props.items():
                    if prop in sel:
                        for n in names:
                            out[f"{table}.{n}"] = df.get(sel[prop])
                for j in ("userId", "personIdExternal", "relatedPersonIdExternal"):
                    if j in df.columns:
                        out[f"__{j}"] = df[j]
                for p, path in sel.items():  # the extra properties, skipping files and deferred links
                    if p.startswith("+") and path in df.columns and f"{table}.{path}" not in out.columns \
                            and not df[path].map(lambda v: isinstance(v, (dict, bytes, bytearray))).any():
                        out[f"{table}.{path}"] = df[path]
                dated = next((f"{table}.{n}" for p in sel for n in props.get(p, ()) if n in date_keys),
                             None) if base else None
                # history keys: the dictionary column the date key maps to, else the SF property under its own name
                hcols = []
                for hp in hprops:
                    named = [f"{table}.{n}" for p in sel if sel[p] == hp for n in props.get(p, ())]
                    if not named:
                        named = [f"{table}.{hp}"]
                        out[named[0]] = df.get(hp)
                    hcols.append(named[0])
                dated = dated or (hcols[0] if hcols else None)
                out.attrs["history_keys"] = hcols
                if dated or (asof and "startDate" in df.columns):
                    out["__asof"] = pd.to_datetime(out[dated] if dated else df["startDate"], errors="coerce")
                if pending and "startDate" in df.columns:
                    out["__start"] = pd.to_datetime(df["startDate"], errors="coerce")
                if related:  # the related person's own id meets the relationship's relatedPersonIdExternal
                    out = out.drop(columns=["__userId"], errors="ignore").rename(
                        columns={"__personIdExternal": "__relatedPersonIdExternal"})
                return out, missing, None

            # the entity holding the date key is the base frame, so its history rows survive the left joins
            # in history mode an effective-dated entity leads, so the undated ones join onto its history rows
            hist_keys: list[str] = []
            for key, props in sorted(by_entity.items(), key=lambda kv: (
                    full and (kv[0].endswith("*") or not dated_props(kv[0].removesuffix(RELATED), kv[1])),
                    not any(set(n) & date_keys for n in kv[1].values()))):
                ent, related = key.removesuffix(RELATED), key.endswith(RELATED)
                # "Family*": every per-country entity set of one object (PerGlobalInfoBRA, …), rows stacked
                members = self._sf_family(connector, ent.rstrip("*")) if ent.endswith("*") else [ent]
                outs, gone = [], None
                for member in members:
                    out, missing, status = read_one(member, props, related, merged is not None)
                    # a per-country set carries its country in its name (PerGlobalInfoBRA), not as a property
                    if ent.endswith("*") and out is not None and "COUNTRY" in missing and "COUNTRY" in t.fields:
                        out[f"{table}.COUNTRY"] = member[len(ent) - 1:]
                        missing = missing - {"COUNTRY"}
                    gone = missing if gone is None else gone & missing
                    if status:
                        if status[0] == "failed":
                            failed = True
                        else:
                            refused = refused or status[0] == "not_permitted"
                            absent.append(status[1])
                            absent_keys.add(key)
                        coverage.append({"table": f"{table}←{member}", "status": status[0], "entity": member,
                                         "detail": status[1]})
                    if out is not None:
                        outs.append(out)
                unavailable |= gone if gone is not None else {n for names in props.values() for n in names}
                if not members:
                    absent.append(f"no {ent} entity set in this tenant")
                    absent_keys.add(key)
                if not outs:
                    continue
                out = pd.concat(outs, ignore_index=True) if len(outs) > 1 else outs[0]
                if merged is None:
                    merged = out
                    hist_keys = outs[0].attrs.get("history_keys", [])
                else:
                    on = [c for c in ("__userId", "__personIdExternal", "__relatedPersonIdExternal")
                          if c in merged.columns and c in out.columns]
                    # an extra property both entities hold (lastModifiedDateTime) keeps the first entity's value
                    out = out.drop(columns=[c for c in out.columns if c in merged.columns and not c.startswith("__")])
                    if on and "__asof" in merged.columns and "__asof" in out.columns:
                        merged = _asof_join(merged, out, on)
                    elif on and "__start" in out.columns and "__asof" not in merged.columns:
                        # the record in force today, else the earliest future one; highest seqNumber on a tie
                        seq = f"{table}.SEQ_NUMBER"
                        if seq in out.columns:
                            out = out.iloc[pd.to_numeric(out[seq], errors="coerce").fillna(-1).argsort(kind="stable")]
                        merged = _asof_join(merged.assign(__asof=pd.Timestamp.today().normalize()),
                                            out.rename(columns={"__start": "__asof"}), on).drop(columns="__asof")
                    else:
                        # First row per key wins (PerNationalId, PerEmail), primary record first when the table maps isPrimary.
                        out = _primary_first(out, f"{table}.IS_PRIMARY")
                        merged = merged.merge(out.drop(columns="__asof", errors="ignore").drop_duplicates(subset=on)
                                              if on else out, how="left", on=on) if on else merged
            if merged is None:
                if not failed:  # every entity absent, or none has a property the dictionary maps
                    coverage.append({"table": table, "status": "not_permitted" if refused else "not_in_system", "entities": sorted(by_entity),
                                     "unavailable_fields": sorted(unavailable),
                                     "detail": ("; ".join(absent) if len(absent_keys) == len(by_entity)
                                                else "no dictionary property in tenant $metadata")[:300]})
                continue
            # The entity carrying the table's business key may be absent or refused (Successor needs the
            # succession permission). Rows from the secondary entities alone (every User) are not records
            # of this table, so the table is not extracted rather than filled with keyless rows.
            mapped = {n for props in by_entity.values() for names in props.values() for n in names}
            key_cols = [f"{table}.{k}" for k in t.keys if k in mapped]
            if key_cols and len(by_entity) > 1 and len(merged) and not any(
                    c in merged.columns and merged[c].notna().any() for c in key_cols):
                coverage.append({"table": table, "status": "failed" if failed else "not_permitted" if refused
                                 else "not_in_system",
                                 "entities": sorted(by_entity), "unavailable_fields": sorted(unavailable),
                                 "detail": ("no entity returned the key field(s) "
                                            + ", ".join(k.split(".", 1)[1] for k in key_cols))})
                continue
            merged = merged.drop(columns=[c for c in merged.columns if c.startswith("__")])
            extra = {}
            if full:  # the load key: business key + effective date (+ seqNumber); a repeat is reported
                keys = [c for c in dict.fromkeys(key_cols + hist_keys) if c in merged.columns]
                extra = {"history": "full", "keys": [k.split(".", 1)[1] for k in keys],
                         "duplicate_keys": int(merged.duplicated(subset=keys).sum()) if keys else 0}
            # BOOLEAN fields arrive as Python bool from OData V2 JSON; astype("string") would give
            # "True"/"False", but rules match the lowercase 'true'/'false' form (same normalisation
            # as _extract_rest below, so a rule's target_when/applies_when 'true' match works for
            # every connector, not just REST ones).
            for f in t.fields.values():
                col = f"{table}.{f.name}"
                if (f.type or "").upper() == "BOOLEAN" and col in merged.columns:
                    merged[col] = merged[col].map(lambda v: str(v).lower() if v is not None and v == v else v)
            merged = _mark_current(merged, table, key_cols, hist_keys)
            frames[table] = merged
            coverage.append({"table": table, "status": "live", "rows": len(merged),
                             "entities": sorted(by_entity), "unavailable_fields": sorted(unavailable), **extra})
        # an entity's Edm.Binary properties are files: the canonical tables never select them, so say so
        from sap.successfactors import binary_properties as _binary
        for c in coverage:
            if c.get("status") == "live" and self._sf_edmx and (files := {
                    f"{e}.{p}": "not_selected" for e in c.get("entities") or ()
                    for p in _binary(self._sf_edmx).get(e, ())}):
                c["files"] = files
        if full:
            self._sf_raw_sets(connector, modules, frames, coverage, sink=sink, skip=skip, dictionary=dictionary)
            self._sf_picklists(connector, dictionary, wanted, frames, coverage,
                               {p["picklist"] for d in generated.values() for p in d["properties"].values()
                                if p["picklist"]})
        # every other entity set, skipping what the canonical tables and the move's raw sets already read
        read = set(models) | {e for c in coverage for e in [c.get("entity"), *(c.get("entities") or ())] if e}
        coverage += self._sf_every_entity_set(connector, read, frames, sink, skip=skip, full=full, delta=delta)
        coverage += self._sf_children(connector, coverage, frames, sink, skip=skip)
        _sf_label_picklists(self._sf_edmx or "", frames, coverage, sources, options, records, null_rules, ov.locale)
        return frames, coverage

    def _sf_raw_sets(self, connector, modules, frames, coverage, put=None, sink=None, skip=None,
                     dictionary=None) -> None:
        """History mode: every move-sequence entity set (instance_move.SF_MOVE_STAGES) of ``modules`` that no
        canonical table read, copied whole as SFRAW_<set>: every property, every effective-dated record, with its
        $metadata key in ``__raw_key__``. One set failing never stops the others. File content
        (instance_move.SF_BLOB_PROPS) is written to object storage as each page arrives, via ``put``.

        With a ``sink`` each set goes to it as an iterator of page frames, in server order (raw_records sorts
        oldest first at replay), so a set of any size holds one page in memory; without one it lands in
        ``frames`` whole, oldest first. A table in ``skip`` was staged by an earlier run and is not read again."""
        from api.services.migration import instance_move as im
        from sap.successfactors import FULL_HISTORY, entity_keys, history_props

        covered = {e for c in coverage for e in c.get("entities") or ()}
        if dictionary is not None:  # covered: only the set a move step loads from a canonical table (its OWNED
            from api.services.migration.load_plan import load_orders  # table's entity); every other set a canonical
            owned = {t for ts in load_orders(dictionary).values() for t in ts}  # table reads (TalentPool on
            covered = set()  # SUCCESSIONCANDIDATE) is still read raw, or the move would not load it (slice L10e)
            for c in coverage:
                tb = dictionary.table(c.get("table") or "") if c.get("table") in owned else None
                ent = im.table_entity(tb)[0] if tb is not None else None
                covered |= {ent} & set(c.get("entities") or ()) if ent else set()
        names: list[str] = []
        for _, mods, sets in im.SF_MOVE_STAGES:
            if not set(modules) & set(mods):
                continue
            for pattern in sets:
                names += self._sf_family(connector, pattern[:-1]) if pattern.endswith("*") else [pattern]
        every = self._sf_family(connector, "")  # also reads $metadata when no family pattern did
        known = set(every) if self._sf_edmx else None
        for ent in dict.fromkeys(names):
            table = im.RAW_PREFIX + ent
            if ent in covered:
                continue
            if ent in self._sf_excluded():
                coverage.append({"table": table, "status": "excluded", "entities": [ent], "raw": True})
                continue
            if skip and table in skip and sink is not None:  # staged by an earlier run of this version
                coverage.append({**skip[table], "table": table, "resumed": True})
                continue
            if known is not None and ent not in known:
                coverage.append({"table": table, "status": "not_in_system", "entities": [ent], "raw": True})
                continue
            keys = entity_keys(self._sf_edmx, ent) if self._sf_edmx else None
            kw: dict[str, Any] = dict(FULL_HISTORY) if history_props(keys, set()) else {}
            files = self._sf_files(ent, put)
            if files:  # file content goes to storage page by page (setting on), the frame keeps size and refs only
                kw["on_page"] = im.file_hook(f"move-blobs/{self.tenant_id}/{ent}/", sorted(files[0]), files[1])
            try:
                pages = _sf_pages(connector, ent, **kw)
            except Exception as e:  # the tenant's own answer is the record of what it does not serve
                from sap.sf_preflight import refusal
                why, coe = refusal(e)
                status = "not_in_system" if _not_found(e) else "failed" if why == "source_error" else why
                coverage.append({"table": table, "status": status, "entities": [ent], "detail": str(e)[:300],
                                 "coe": coe, "raw": True, **({"files": {p: status for p in files[0]}} if files else {})})
                continue
            entry = {"table": table, "status": "live", "rows": 0, "entities": [ent], "raw": True,
                     "history": "full", "keys": [], "duplicate_keys": 0, **self._sf_link_info(ent, files)}
            seen: set[str] = set()  # ponytail: every key string of the set held for the duplicate count

            def framed(pages=pages, table=table, keys=keys, entry=entry, seen=seen, ent=ent):
                for df in pages:
                    df = _sf_structures(df, entry, self._sf_parents.get(ent))
                    kcols = [k for k in keys or () if k in df.columns]
                    df = df.rename(columns=lambda c: c if c.startswith("__") else f"{table}.{c}")
                    if kcols:
                        df["__raw_key__"] = ["|".join(f"{k}={v}" for k, v in zip(kcols, row))
                                             for row in df[[f"{table}.{k}" for k in kcols]].itertuples(index=False)]
                        before = len(seen)
                        seen.update(df["__raw_key__"])
                        entry["keys"] = kcols
                        entry["duplicate_keys"] += len(df) - (len(seen) - before)
                    entry["rows"] += len(df)
                    yield df

            coverage.append(entry)
            try:
                if sink is not None:
                    sink(table, framed(), entry)
                    continue
                parts = list(framed())
                df = pd.concat(parts, ignore_index=True) if parts else pd.DataFrame()
                eff = next((f"{table}.{c}" for c in im._EFFECTIVE_PROPS if f"{table}.{c}" in df.columns), None)
                if eff:
                    df = df.iloc[pd.to_datetime(df[eff], errors="coerce", utc=True).argsort(kind="stable")]
                frames[table] = df.reset_index(drop=True)
            except _SFPageError as e:
                entry.update(status="failed", detail=str(e))

    @staticmethod
    def _sf_picklists(connector, dictionary, tables, frames, coverage, extra: frozenset[str] | set[str] = frozenset()) -> None:
        """History mode: every option, active or not, of each picklist the read tables reference, and the ``extra``
        ones (the generated tables' picklists), as table PICKLIST_OPTION (the PickListValueV2 properties discovery
        reads)."""
        names = sorted({f.picklist for n in tables if (t := dictionary.table(n)) is not None
                        and t.provenance.startswith("canonical:successfactors")
                        for f in t.fields.values() if f.picklist} | set(extra))
        reads = []
        for pl in names:
            for select in (["PickListV2_id", "externalCode", "status", "optionId"],
                           ["PickListV2_id", "externalCode", "status"]):  # optionId: legacy picklists only
                try:
                    reads.append(connector.read_entity_set("PickListValueV2", select=select,
                                                           filter_expr=f"PickListV2_id eq '{pl}'"))
                    break
                except Exception as e:
                    err = str(e)[:300]
            else:
                coverage.append({"table": f"PICKLIST_OPTION←{pl}", "status": "failed", "detail": err})
        if reads:
            df = pd.concat(reads, ignore_index=True)
            frames["PICKLIST_OPTION"] = df.rename(columns=lambda c: f"PICKLIST_OPTION.{c}")
            coverage.append({"table": "PICKLIST_OPTION", "status": "live", "rows": len(df),
                             "entities": ["PickListValueV2"], "history": "full",
                             "keys": ["PickListV2_id", "externalCode"], "picklists": names})

    @staticmethod
    def _change_document_archive(connector, dictionary, plans, coverage, frames, sink) -> None:
        """History mode on ABAP: every CDPOS row logged against a planned table (by TABNAME, any module),
        then every CDHDR row of the object classes those rows and sap/change_documents.py name; every DDIC
        field but the client. Archive only: kept for reference, never replayed into the target."""
        from sap.change_documents import delta_tables

        tables = sorted(plans)
        classes = {c for c, _ in delta_tables(tables, dictionary).values()}
        for table, by, values in (("CDPOS", "TABNAME", tables), ("CDHDR", "OBJECTCLAS", None)):
            t = dictionary.table(table)
            base = {"table": table, "purpose": "data", "archive_only": True, "history": "full"}
            values = sorted(classes) if values is None else values
            if t is None or not values:
                coverage.append({**base, "status": "not_in_system",
                                 "detail": f"{table} not in this system's dictionary" if t is None
                                 else "no change document names a planned table"})
                continue
            try:
                # ponytail: CDPOS by TABNAME is not prefix-indexed, a full scan per table on a big system
                df = pd.concat([connector.read_table_full(table, [f for f in t.fields if f != "MANDANT"],
                                                          list(t.keys), where=f"{by} = '{v}'")
                                for v in values], ignore_index=True)
            except SAPConnectorError as e:
                coverage.append({**base, "status": "failed", "detail": str(e)[:300]})
                continue
            if table == "CDPOS" and "OBJECTCLAS" in df.columns:
                classes |= set(df["OBJECTCLAS"].dropna().astype(str))
            entry = {**base, "status": "live", "rows": len(df), by.lower(): values, "complete": True}
            coverage.append(entry)
            framed = df.rename(columns={c: f"{table}.{c}" for c in df.columns})
            if sink is not None:
                sink(table, framed, entry)
            else:
                frames[table] = framed

    def _sf_every_entity_set(self, connector, already: set[str], frames: dict, sink=None,
                             skip: Optional[dict[str, dict]] = None, workers: int | None = None,
                             full: bool = True, delta: Optional[DeltaRequest] = None) -> list[dict]:
        """Every entity set of the tenant's $metadata the canonical tables did not read, as its own raw table
        (named after the entity set, columns "Entity.property"): a full export of the live system for
        migration, MDF exports and workbook fills, with all effective-dated history.

        A set SF refuses is reported with the status its COE code gives (sap/sf_preflight.py: not_permitted,
        feature_off, key_read_only, not_in_system, source_error) and the code itself, so the gap is listed
        without failing the extraction. A set the pre-flight found refused or absent is not requested again,
        nor is one it counted 0 that is not effective dated (its $count would hide past and future records).
        A normal run (not ``full``) also skips the sets SAP tags as user-interface content (sap/sf_tables
        NON_DATA_TAGS: themes, Success Store), with the tag as the reason.

        Sets are read ``workers`` at a time (MERIDIAN_SF_READ_WORKERS, default 4: SF throttles per tenant).
        With a ``sink``, each reader spools its pages to a local file and the calling thread hands the sets to
        the sink one at a time, as they finish, so storing stays single-threaded and one page per reader is in
        memory. A set in ``skip`` (staged by an earlier run of the same version) is not read again: its
        entry comes back with ``resumed``.

        Each read set's entry carries ``source_rows`` (the pre-flight $count) and ``complete``: rows read equal
        that count, or, where every effective-dated record or every user status was asked for, at least it
        (the $count holds today's records only). A short read is never complete.

        Each read set with a last-change stamp in its $metadata carries ``watermark`` (delta_extraction.sf_watermark).
        With ``delta``, a set with a stamp, a key and a baseline watermark is read changed rows only and merged over
        the baseline; its entry has ``delta`` {mode last_modified, since, reread} and is complete, since a $count
        cannot measure a merge. Any other set is read in full with ``delta`` {mode hash, reason}."""
        import os
        from concurrent.futures import ThreadPoolExecutor, as_completed

        from api.services.migration import instance_move as im
        from sap.successfactors import catalogue

        out: list[dict] = []
        if not hasattr(connector, "read_entity_set"):
            return out
        checked = {r["set"]: r for r in getattr(self, "sf_preflight", None) or []}
        every = self._sf_family(connector, "")  # reads the service $metadata once, if not read yet
        from api.services.delta_extraction import sf_since_filter
        from sap.sf_tables import non_data
        sets = catalogue(self._sf_edmx)["sets"] if self._sf_edmx else {}
        cat = {"sets": sets}
        dated = {n for n, x in sets.items() if x["effective_dated"]}
        marks = delta.watermarks if delta is not None else {}
        todo: list[dict] = []
        hooks: dict[str, dict] = {}  # each set's file hook (sap: on_page), kept off its coverage entry
        for ent in every:
            if ent in already:
                continue
            if skip and ent in skip and sink is not None:
                out.append({**skip[ent], "table": ent, "resumed": True})
                continue
            entry: dict = {"table": ent, "entity": ent, "raw": True}
            # binary properties (Attachment.fileContent, Photo.photo) are files, not fields: each keeps its size,
            # and its content (in storage) only when the system's file setting is on
            files = self._sf_files(ent)
            if files:
                hooks[ent] = {"on_page": im.file_hook(f"sf-files/{self.tenant_id}/{ent}/", sorted(files[0]), files[1])}
            entry.update(self._sf_link_info(ent, files))
            out.append(entry)
            pre = checked.get(ent)
            # a definite refusal is not asked again; a source_error (a 500 on $count) is still read
            if pre and pre["status"] in ("not_permitted", "feature_off", "key_read_only", "not_in_system",
                                         "excluded"):
                entry.update(status=pre["status"], coe=pre.get("coe"), detail=pre.get("detail") or "pre-flight")
                if files:
                    entry["files"] = {p: pre["status"] for p in files[0]}
                continue
            if pre and pre.get("count") is not None:
                entry["source_rows"] = pre["count"]
            if not full and (tag := non_data((sets.get(ent) or {}).get("tags") or [])):
                entry.update(status="excluded", skipped="non_data",
                             detail=f"SAP tags it {tag}: user-interface content, not data; read in a history run")
                continue
            if entry.get("source_rows") == 0 and ent not in dated:
                entry.update(status="live", rows=0, complete=True, skipped="empty",
                             detail="pre-flight $count 0: not requested")
                continue
            s = cat["sets"].get(ent) or {}
            if lm := s.get("last_modified"):
                entry["last_modified"] = lm[0]
            if delta is not None:
                entry["delta"] = {"mode": "last_modified", "property": lm[0], "since": marks[ent], "keys": s["keys"],
                                  "filter": sf_since_filter(lm[0], lm[1], marks[ent])} if lm and s.get("keys") and marks.get(ent) \
                    else {"mode": "hash", "reason": "no last-modified property" if not lm else
                          "no key" if not s.get("keys") else "no watermark in the baseline"}
            todo.append(entry)
        workers = max(1, workers or int(os.getenv("MERIDIAN_SF_READ_WORKERS", "4")))
        parents = self._sf_parents
        pool = ThreadPoolExecutor(max_workers=workers, thread_name_prefix="sf-read")
        futures = [pool.submit(self._sf_read_set, connector, e, sink is not None, hooks.get(e["entity"]) or {},
                               parents.get(e["entity"]), delta.load_baseline if delta is not None else None)
                   for e in todo]
        handed: set = set()
        try:
            for fut in as_completed(futures):
                handed.add(fut)
                entry, result = fut.result()
                if result is None:
                    continue
                if sink is None:
                    frames[entry["table"]] = result
                    continue
                try:
                    sink(entry["table"], _unspool(result), entry)
                finally:
                    os.unlink(result)
        finally:
            # a failed store or a cancelled run: queued sets are not read, the running ones' spools are removed
            pool.shutdown(wait=True, cancel_futures=True)
            for fut in futures:
                if fut not in handed and fut.done() and not fut.cancelled() and fut.exception() is None \
                        and isinstance(spooled := fut.result()[1], str):
                    os.unlink(spooled)
        return out

    @property
    def _sf_parents(self) -> dict[str, list[dict]]:
        """{child set: its composite and shared parent links} of this extraction's $metadata (sap/sf_children)."""
        from sap.sf_children import tenant_links
        edmx = getattr(self, "_sf_edmx", None)
        return tenant_links(edmx)[1] if edmx else {}

    def _sf_files(self, ent: str, put=None):
        """(file properties of ``ent``, the storage writer when its content is read, else None); None when the set
        holds no file. Content is read only with ``put`` given or the system's file setting on (sf_file_content)."""
        from api.services.migration import instance_move as im
        from sap.successfactors import binary_properties
        edmx = getattr(self, "_sf_edmx", None)
        props = set(binary_properties(edmx).get(ent, ())) if edmx else set()
        if not props and ent in im.SF_BLOB_PROPS:
            props = {im.SF_BLOB_PROPS[ent]}
        if not props:
            return None
        return props, put if put is not None else (_put_blob if getattr(self, "sf_file_content", False) else None)

    def _sf_link_info(self, ent: str, files) -> dict:
        """Coverage additions of a raw set: its files (spooled or metadata_only) and its parent links."""
        info: dict = {}
        if files:
            info["files"] = {p: "spooled" if files[1] else "metadata_only" for p in sorted(files[0])}
        if parents := self._sf_parents.get(ent):
            info["parents"] = [{"set": lk["parent"], "navigation": lk["navigation"], "link": lk["link"],
                                "columns": lk["columns"]} for lk in parents]
        return info

    def _sf_file_setting(self, system_id) -> bool:
        """The system's file setting: tenant_settings ``sf_file_content.<system id>`` true reads file content into
        storage. Off by default: only each file's size and its record's own metadata are read."""
        from api.services.migration.instance_move import FILE_SETTING
        if getattr(self, "session", None) is None or not system_id:
            return False
        from sqlalchemy import text as _text
        nested = getattr(self.session, "begin_nested", None)
        try:  # in a savepoint: a failed read never rolls back what the extraction already wrote in this session
            with nested() if callable(nested) else contextlib.nullcontext():
                v = self.session.execute(_text("SELECT value FROM tenant_settings WHERE tenant_id = :t AND key = :k"),
                                         {"t": str(getattr(self, "tenant_id", "")),
                                          "k": f"{FILE_SETTING}.{system_id}"}).scalar()
        except Exception as e:  # noqa: BLE001 - a missing setting is the default, never a failed extraction
            logger.warning("file setting of %s not read: %s", system_id, e)
            return False
        return v is True or (isinstance(v, dict) and v.get("enabled") is True) or str(v).lower() == "true"

    def _sf_children(self, connector, coverage: list[dict], frames: dict, sink=None, chunk: int = 8,
                     skip: Optional[dict[str, dict]] = None) -> list[dict]:
        """Every one-to-many navigation whose child does not carry its parent's key (sap/sf_children ``expand``
        links), read through ``$expand`` on each parent set that returned rows, as table ``<Parent>__<nav>``: the
        parent key, ``__parent_key__`` and the child's properties (only its key when the child set is read on its
        own with data). Navigations go ``chunk`` to a request; a refused request is retried one navigation at a
        time, and a navigation SF still refuses gets a coverage line with its status and COE code. A link whose
        parent, child or table is excluded on this system (its overrides) is not read; one in ``skip`` (staged by an
        earlier run of the same version, with a ``sink``) comes back with ``resumed``."""
        from sap.sf_children import child_rows, link_table, tenant_links
        from sap.sf_preflight import refusal
        from sap.successfactors import catalogue
        edmx = getattr(self, "_sf_edmx", None)
        if not edmx or not callable(getattr(type(connector), "iter_entity_set", None)):
            return []
        cat = catalogue(edmx)
        read = {e for c in coverage if c.get("rows") for e in [c.get("entity"), *(c.get("entities") or ())] if e}
        excluded = self._sf_excluded()
        groups: dict[str, list[dict]] = {}
        out: list[dict] = []
        for lk in tenant_links(edmx)[0]:
            if not (lk["link"] == "expand" and lk["parent"] in read and lk["parent_keys"]):
                continue
            table = link_table(lk["parent"], lk["navigation"])
            if excluded & {lk["parent"], lk["child"], table}:
                out.append({"table": table, "status": "excluded", "raw": True, "parent": lk["parent"],
                            "navigation": lk["navigation"], "child": lk["child"], "link": "expand"})
                continue
            if skip and table in skip and sink is not None:
                out.append({**skip[table], "table": table, "resumed": True})
                continue
            groups.setdefault(lk["parent"], []).append(lk)

        def select(lk: dict) -> list[str]:
            ck = (cat["types"].get(lk["child_type"] or "") or {}).get("keys") or []
            return [f"{lk['navigation']}/{k}" for k in ck] if lk["child"] in read and ck else [lk["navigation"]]

        def one(parent: str, lks: list[dict]) -> None:
            kw: dict[str, Any] = {"from_date": "1900-01-01"} if cat["sets"][parent]["effective_dated"] else {}
            rows: dict[str, list[dict]] = {lk["navigation"]: [] for lk in lks}
            dropped: dict[str, set[str]] = {lk["navigation"]: set() for lk in lks}
            binary = {lk["navigation"]: {p for p, v in ((cat["types"].get(lk["child_type"] or "") or {})
                                                     .get("properties") or {}).items() if v["type"] == "Edm.Binary"}
                      for lk in lks}
            for page in connector.iter_entity_set(parent, select=lks[0]["parent_keys"] + [s for lk in lks
                                                                                          for s in select(lk)],
                                                  expand=[lk["navigation"] for lk in lks], nested=True, **kw):
                for lk in lks:
                    r, d = child_rows(page, lk, binary[lk["navigation"]])
                    rows[lk["navigation"]] += r
                    dropped[lk["navigation"]] |= d
            for lk in lks:
                table = link_table(parent, lk["navigation"])
                df = pd.DataFrame(rows[lk["navigation"]])
                df = df.rename(columns={c: c if c.startswith("__") else f"{table}.{c}" for c in df.columns})
                entry = {"table": table, "status": "live", "rows": len(df), "raw": True, "parent": parent,
                         "navigation": lk["navigation"], "child": lk["child"], "link": "expand",
                         "parent_keys": lk["parent_keys"]}
                if dropped[lk["navigation"]]:
                    entry["dropped_columns"] = sorted(dropped[lk["navigation"]])
                if binary[lk["navigation"]]:
                    entry["files"] = {p: "metadata_only" for p in sorted(binary[lk["navigation"]])}
                out.append(entry)
                if len(df):
                    if sink is not None:
                        sink(table, iter([df]), entry)
                    else:
                        frames[table] = df

        for parent, lks in sorted(groups.items()):
            for i in range(0, len(lks), chunk):
                part = lks[i:i + chunk]
                try:
                    one(parent, part)
                except Exception as e:  # noqa: BLE001 - a navigation SF refuses is a reported gap, never a failed run
                    if len(part) > 1:
                        for lk in part:
                            try:
                                one(parent, [lk])
                            except Exception as e1:  # noqa: BLE001
                                out.append(self._sf_child_refused(parent, lk, e1, refusal))
                    else:
                        out.append(self._sf_child_refused(parent, part[0], e, refusal))
        return out

    @staticmethod
    def _sf_child_refused(parent: str, lk: dict, e: Exception, refusal) -> dict:
        from sap.sf_children import link_table
        why, coe = refusal(e)
        return {"table": link_table(parent, lk["navigation"]), "status": why, "coe": coe, "raw": True,
                "parent": parent, "navigation": lk["navigation"], "child": lk["child"], "link": "expand",
                "detail": str(e)[:300]}

    def _sf_generate_tables(self, dictionary, system_id) -> dict[str, dict]:
        """A generated table definition for every set the pre-flight found holding data that the dictionary does not
        map (sap/sf_tables.py), stored for this system so the dictionary and the check run know them. Empty when
        the pre-flight or the $metadata is not available; a stored set is then kept as it was."""
        from api.services.source_design import store_generated
        from sap.sf_tables import generate
        from sap.successfactors import catalogue

        with_data = {r["set"] for r in getattr(self, "sf_preflight", None) or [] if r.get("has_data")}
        if not with_data or not getattr(self, "_sf_edmx", None):
            return {}
        defs = generate(catalogue(self._sf_edmx), with_data, dictionary)
        if self.session is not None and system_id:
            store_generated(self.session, str(self.tenant_id), system_id, defs)
        return defs

    @staticmethod
    def _sf_read_set(connector, entry: dict, spool: bool, kw: dict | None = None,
                     parents: list[dict] | None = None,
                     baseline: Optional[Callable[[str, Optional[list[str]]], Optional[pd.DataFrame]]] = None
                     ) -> tuple[dict, Any]:
        """One raw set, read in a worker thread: (its coverage entry, completed in place; the frame, or with
        ``spool`` the path of a local file of its pickled page frames; None when nothing is to be stored).
        ``kw`` goes to the reader (its file hook, ``on_page``); ``parents`` are its composite parent links.
        An entry whose ``delta`` is last_modified reads the changed rows only and merges them over ``baseline``'s
        copy of the set; without a copy, or when SF refuses the filter, it is read in full (``delta`` mode hash)."""
        import os
        import pickle
        import tempfile
        from datetime import datetime, timezone

        from api.services.delta_extraction import merge_by_key, sf_watermark
        from sap.sf_preflight import refusal
        from sap.successfactors import entity_filter

        ent = entry["entity"]
        started = time.monotonic()
        d = entry.get("delta") or {}
        since = d.get("filter") if d.get("mode") == "last_modified" else None
        base = baseline(ent, None) if since and baseline is not None else None
        if since and base is None:
            since = None
            entry["delta"] = {"mode": "hash", "reason": "the baseline holds no copy of the set"}

        def open_pages(flt: Optional[str]) -> tuple[bool, Any]:
            fkw = {"filter_expr": flt} if flt else {}
            try:  # all effective-dated history; SF refuses fromDate on a set that is not dated
                return True, _sf_pages(connector, ent, from_date="1900-01-01", **{**(kw or {}), **fkw})
            except Exception as e:
                if _status(e) != 400:
                    raise
                return False, _sf_pages(connector, ent, **{**(kw or {}), **fkw})

        try:
            try:
                history, pages = open_pages(since)
            except Exception as e:
                if not since or _status(e) != 400:
                    raise
                since = base = None  # SF refused the stamp filter: a full read, compared by row hash
                entry["delta"] = {"mode": "hash", "reason": "SF refused the last-modified filter"}
                history, pages = open_pages(None)
        except Exception as e:
            # a raw set is extra coverage: an SF server error on it is a reported gap, never a failed run
            why, coe = refusal(e)
            entry.update(status=why, coe=coe, detail=str(e)[:300])
            if entry.get("files"):
                entry["files"] = {p: why for p in entry["files"]}
            return entry, None
        entry.update(status="live", rows=0)
        parts: list[pd.DataFrame] = []
        # a delta's changed rows are few and merged whole before they are spooled
        fh = tempfile.NamedTemporaryFile(prefix=f"sf-{ent}-", suffix=".pkl", delete=False) \
            if spool and not since else None
        lm, latest = entry.get("last_modified"), ""
        try:
            for df in pages:  # one server page at a time: a set of any size holds one page in memory
                if lm in df.columns and len(stamps := df[lm].dropna().astype(str)):
                    latest = max(latest, stamps.max())
                # deferred navigations are links (the child pass reads them); files keep only <prop>@bytes
                df = _sf_structures(df, entry, parents)
                # file content never sits in a frame, even from a reader that did not run the file hook
                df = df.drop(columns=[c for c in entry.get("files") or () if c in df.columns])
                entry["rows"] += len(df)
                df = df.rename(columns={c: c if c.startswith("__") else f"{ent}.{c}" for c in df.columns})
                if fh is not None:
                    pickle.dump(df, fh, protocol=pickle.HIGHEST_PROTOCOL)
                else:
                    parts.append(df)
        except _SFPageError as e:
            entry.update(status="source_error", detail=str(e))
            if fh is not None:
                fh.close()
                os.unlink(fh.name)
            return entry, None
        if fh is not None:
            fh.close()
        entry["seconds"] = round(time.monotonic() - started, 1)
        if (paging := (getattr(connector, "paging", None) or {}).get(ent)) is not None:
            entry["paging"] = paging
        # the next delta's start: set on the entry, so it is kept only once the set is stored
        wm = sf_watermark(latest, datetime.now(timezone.utc).replace(tzinfo=None)) or ""
        if wm := max(wm, d["since"]) if since else wm:  # a delta that read nothing keeps its start
            entry["watermark"] = wm
        expected = entry.get("source_rows")
        if since and base is not None:  # changed rows merged by key over the baseline; SF returns no deleted rows, so none is removed
            fresh = pd.concat(parts, ignore_index=True) if parts else pd.DataFrame()
            keys = [f"{ent}.{k}" for k in d["keys"]]
            if len(fresh) and not set(keys) <= set(fresh.columns):
                entry.update(status="source_error", detail=f"the changed rows lack the key {d['keys']}")
                return entry, None
            base = base.rename(columns=lambda c: f"{ent}.{c}")
            merged = merge_by_key(base, fresh, keys) if len(fresh) else base
            entry["delta"]["reread"] = len(fresh)
            entry.update(rows=len(merged), complete=True)
            if not spool:
                return entry, merged
            with tempfile.NamedTemporaryFile(prefix=f"sf-{ent}-", suffix=".pkl", delete=False) as out:
                pickle.dump(merged, out, protocol=pickle.HIGHEST_PROTOCOL)
            return entry, out.name
        if expected is not None:
            # $count counts today's records of a dated set and active users only: a wider read may return more
            wider = history or entity_filter(ent, None) is not None
            entry["complete"] = entry["rows"] == expected or (wider and entry["rows"] > expected)
            if entry["rows"] < expected:
                entry["detail"] = f"read {entry['rows']} of the {expected} rows SF counted"
        if fh is not None:
            return entry, fh.name
        return entry, pd.concat(parts, ignore_index=True) if parts else pd.DataFrame()

    def _sf_preflight(self, connector, workers: int | None = None, force: bool = False) -> list[dict]:
        """The pre-flight (sap/sf_preflight.py) of every set in the tenant's catalogue: count and SF status per
        set, kept on the manager as ``sf_preflight`` so the extract skips what SF refuses. Empty when the
        connector cannot count or the $metadata is unreadable. Taken from the system's cache when the document
        is unchanged (api/services/sf_catalogue_cache.py); ``force`` probes afresh."""
        import os

        from sap.sf_preflight import preflight

        self.sf_preflight: list[dict] = []
        if callable(getattr(type(connector), "count", None)):
            self._sf_family(connector, "")
            if self._sf_edmx:
                def run() -> list[dict]:
                    return preflight(connector, self._sf_edmx, workers or int(os.getenv("MERIDIAN_SF_PREFLIGHT_WORKERS",
                                                                                         "4")), self._sf_excluded())
                if self._sf_cached():
                    from api.services import sf_catalogue_cache
                    self.sf_preflight = sf_catalogue_cache.preflight(self.session, self.tenant_id, self._sf_system_id,
                                                                     self._sf_meta_hash, run, force)[0]
                else:
                    self.sf_preflight = run()
        return self.sf_preflight

    def _sf_scope(self, connector, system_id):
        """The SF system this manager reads: its overrides (api/services/source_overrides.py), whose page size goes
        on the connector, and the key of its catalogue cache."""
        from api.services.source_overrides import load

        self._sf_system_id = system_id
        self.sf_overrides = load(getattr(self, "session", None), getattr(self, "tenant_id", None), system_id)
        if self.sf_overrides.page_size:
            connector.page_size = self.sf_overrides.page_size
        return self.sf_overrides

    def _sf_excluded(self) -> frozenset[str]:
        ov = getattr(self, "sf_overrides", None)
        return ov.excluded_sets if ov else frozenset()

    def _sf_cached(self) -> bool:
        """The catalogue cache applies: a session, a tenant and a system to key it by."""
        return bool(getattr(self, "session", None) is not None and getattr(self, "tenant_id", None)
                    and getattr(self, "_sf_system_id", None))

    def _sf_family(self, connector, prefix: str) -> list[str]:
        """The tenant's entity sets of a family (PerGlobalInfo → PerGlobalInfoBRA, …; Goal_ → each goal plan),
        from the catalogue of one whole-service $metadata read per extraction; "" is every set."""
        from sap.successfactors import family

        if getattr(self, "_sf_edmx", None) is None:
            try:
                if self._sf_cached() and hasattr(connector, "metadata"):
                    from api.services import sf_catalogue_cache
                    self._sf_edmx, self._sf_meta_hash, self.sf_catalogue_hit = sf_catalogue_cache.metadata(
                        self.session, self.tenant_id, self._sf_system_id, connector)
                else:
                    self._sf_edmx = connector.metadata() if hasattr(connector, "metadata") else ""
            except Exception as e:
                logger.warning(f"SuccessFactors service $metadata unreadable, entity families skipped: {e}")
                self._sf_edmx = ""
        return family(self._sf_edmx, prefix)

    @staticmethod
    def _sf_entity_model(connector, entity: str) -> tuple[set[str], dict[str, set[str] | None]] | str | None:
        """(properties, {navigation: target properties}) of ``entity`` from the tenant's $metadata; a str
        (why) if the tenant does not have the entity; None if its metadata cannot be read."""
        from sap.successfactors import entity_model

        if not hasattr(connector, "metadata"):
            return None
        try:
            return entity_model(connector.metadata(entity), entity)
        except Exception as e:
            if _not_found(e):
                return str(e)[:300]
            logger.warning(f"SuccessFactors $metadata for {entity} unreadable, selecting unchecked: {e}")
            return None

    @staticmethod
    def _rule_tables(modules) -> set[str]:
        """Tables the rules of ``modules`` read, exists-check targets included."""
        from checks.frames import tables_of
        from checks.runner import _find_module_yaml, extract_target_columns, rule_columns
        import yaml as _yaml

        wanted: set[str] = set()
        null_rules: dict[str, str] = {}  # TABLE.FIELD: the null_check rule on it, for the locale coverage matrix
        for m in modules:
            try:
                for r in _yaml.safe_load(_find_module_yaml(m).read_text()).get("rules", []):
                    wanted |= set(tables_of(rule_columns(r) + extract_target_columns(r)))
                    if r.get("check_class") == "null_check" and r.get("field"):
                        null_rules.setdefault(str(r["field"]).upper(), r["id"])
            except FileNotFoundError:
                continue
        return wanted

    def _extract_s4hc(self, connector, modules, dictionary, label: str = "S/4HANA Cloud"):
        """ECC tables from S/4HANA Cloud OData entities (sap/s4hana_cloud.S4HC_TABLE_MAP), in the
        internal format RFC delivers: dates YYYYMMDD, flags 'X' / ''. Also the on-premise Gateway's V2 APIs
        (extraction_path "odata"), whose dates arrive as /Date(ms)/."""
        from checks.types.domain_value_check import _parse_dates
        from sap.btp import ecc_value
        from sap.s4hana_cloud import S4HC_TABLE_MAP

        frames, reads = {}, {}
        coverage: list[dict[str, Any]] = []
        for table in sorted(self._rule_tables(modules)):
            if table not in S4HC_TABLE_MAP:
                coverage.append({"table": table, "status": "upload_required",
                                 "detail": f"no {label} mapping for this table"})
                continue
            entity, fields, required = S4HC_TABLE_MAP[table]
            if entity not in reads:
                props = sorted({p for e, f, _ in S4HC_TABLE_MAP.values() if e == entity for p in f.values()})
                try:
                    reads[entity] = connector.read_entity_set(entity, select=props)
                except Exception:
                    # a property the tenant's API version lacks fails $select: read all, keep what exists
                    try:
                        reads[entity] = connector.read_entity_set(entity)
                    except Exception as e:
                        reads[entity] = e
            df = reads[entity]
            if isinstance(df, Exception):
                coverage.append({"table": table, "status": "failed", "entity": entity, "detail": str(df)[:300]})
                continue
            out = pd.DataFrame(index=df.index)
            for name, prop in fields.items():
                if prop not in df.columns:
                    continue
                s = df[prop].map(lambda v: ("X" if v else "") if isinstance(v, bool) else v)
                f = dictionary.field(table, name)
                if f is not None and (f.type or "").upper() == "DATS":
                    s = s.map(ecc_value)  # OData V2 /Date(ms)/ -> YYYYMMDD; V4 ISO dates as they were
                    s = _parse_dates(s).dt.strftime("%Y%m%d").where(s.notna() & s.astype("string").ne(""), "")
                out[f"{table}.{name}"] = s
            if required and f"{table}.{required}" in out.columns:
                out = out[out[f"{table}.{required}"].astype("string").str.strip().fillna("").ne("")]
            out = out.drop_duplicates()
            frames[table] = out
            coverage.append({"table": table, "status": "live", "rows": len(out), "entity": entity,
                             "unavailable_fields": sorted(n for n, p in fields.items() if p not in df.columns),
                             **self._api_info(connector, table, entity)})
        return frames, coverage

    @staticmethod
    def _api_info(connector, table: str, entity: str) -> dict:
        """The coverage fields of a read through a released API: the register entry the request matched, its state,
        and the table's own state in SAP's files."""
        from sap.interface_register import describe_read, register

        info = describe_read("", table)
        resolve = getattr(connector, "_resolve_service_path", None)
        path = resolve(entity).rstrip("/") if callable(resolve) else None
        system = getattr(type(connector), "INTERFACE_SYSTEM", "")
        iface = register().http(system, "GET", f"{path}/{entity}") if path and system else None
        if iface is not None:
            info.update(interface=iface.id, interface_state=iface.state)
        return info

    def _extract_rest(self, connector, modules, dictionary, system_type):
        """Concur / Ariba canonical tables (sap/dictionaries/canonical/<system>.yaml): one REST path per
        table, JSON properties renamed to TABLE.FIELD, booleans as 'true' / 'false'."""
        frames, coverage = {}, []
        for table in sorted(self._rule_tables(modules)):
            t = dictionary.table(table)
            if t is None or t.provenance != f"canonical:{system_type}":
                continue
            props = {f.name: f.source for f in t.fields.values() if f.source}
            try:
                df = connector.read_entity_set(t.note, select=sorted(set(props.values())))
            except Exception as e:
                coverage.append({"table": table, "status": "failed", "detail": str(e)[:300]})
                continue
            out = pd.DataFrame(index=df.index)
            for name, prop in props.items():
                if prop in df.columns:
                    s = df[prop]
                    if (t.fields[name].type or "").upper() == "BOOLEAN":
                        s = s.map(lambda v: str(v).lower() if v is not None and v == v else v)
                    out[f"{table}.{name}"] = s
            frames[table] = out
            entry = {"table": table, "status": "live", "rows": len(out),
                     "unavailable_fields": sorted(n for n, p in props.items() if p not in df.columns)}
            if t.note in getattr(connector, "own_reports_only", ()):
                entry.update(partial=True, complete=False,
                             detail="Concur refused user=ALL; only the API user's own reports were read. "
                                    "Grant the connection company-wide expense access.")
            coverage.append(entry)
        return frames, coverage

    # -- Extraction ------------------------------------------------------------

    def extract_module(
        self,
        system_id: str,
        module: str,
        include_config: bool = True,
        max_rows: int = 0,
    ) -> tuple[pd.DataFrame, dict[str, pd.DataFrame]]:
        """Extract data + config for one module from one system.

        Returns (data_df, config_dict).
        """
        system_row = self._load_system(system_id)
        params = self._build_connection_params(system_row)
        system_type = params["system_type"]
        targets = get_extraction_targets(system_type, module, include_config)

        if not targets:
            raise SAPConnectorError(f"No extraction mapping for ({system_type}, {module})")

        data_frames: list[pd.DataFrame] = []
        config_frames: dict[str, pd.DataFrame] = {}

        try:
            connector = self._get_connector(system_type, params)
            try:
                for target in targets:
                    if not target.verified:
                        # Attempted, but never as if verified: say so before the read and on failure.
                        logger.warning("Extracting preview source %s (%s, %s): source name not yet verified "
                                       "against SAP; extraction may fail. %s", target.source, system_type,
                                       module, target.status_reason)
                    try:
                        df = self._extract_target(connector, system_type, target, max_rows)
                        if df.empty:
                            continue

                        if target.rename_map:
                            rename = {k: v for k, v in target.rename_map.items() if k in df.columns}
                            if rename:
                                df = df.rename(columns=rename)

                        if target.is_config:
                            config_frames[target.source] = df
                        else:
                            data_frames.append(df)

                        logger.info(f"Extracted {len(df)} rows from {target.source}")
                    except Exception as e:
                        preview = "" if target.verified else " (preview source, name not verified against SAP)"
                        logger.warning(f"Failed to extract {target.source}{preview}: {e}")
                        continue
            finally:
                connector.close()
        finally:
            for key in ("password", "client_secret", "api_key", "private_key"):
                if key in params:
                    params[key] = ""

        # Merge data frames
        data_df = self._merge_frames(data_frames)

        if config_frames:
            self._store_config_snapshots(system_id, module, config_frames)

        return data_df, config_frames

    def _merge_frames(self, frames: list[pd.DataFrame]) -> pd.DataFrame:
        if not frames:
            return pd.DataFrame()
        merged = frames[0]
        key_fragments = ["USERID", "LIFNR", "KUNNR", "MATNR", "PARTNER",
                         "EQUNR", "ANLN1", "EBELN", "VBELN", "SAKNR"]
        for df in frames[1:]:
            common = set(merged.columns) & set(df.columns)
            key_candidates = [c for c in common
                              if any(k in c.upper() for k in key_fragments)]
            if key_candidates:
                merged = merged.merge(df, on=key_candidates[0], how="outer",
                                      suffixes=("", "_dup"))
                dup_cols = [c for c in merged.columns if c.endswith("_dup")]
                merged = merged.drop(columns=dup_cols)
            else:
                merged = pd.concat([merged, df], ignore_index=True)
        return merged

    def _extract_target(self, connector, system_type: str,
                        target: ExtractionTarget, max_rows: int) -> pd.DataFrame:
        effective_max = max_rows if max_rows > 0 else target.max_rows

        if system_type in ("ecc", "s4hana_onprem", "ewm"):
            from sap.extraction_plan import render_where
            from sap.extraction_registry import text_filters

            flt = target.filter
            if flt and flt == text_filters().get(target.source):  # the tenant's language and class type (W6 spec 7.3)
                from api.services.attr_extraction import extract_settings
                flt = text_filters(extract_settings(self.session, str(self.tenant_id)))[target.source]
            return connector.read_table(
                target.source,
                target.fields if target.fields else [],
                where=render_where(flt) if flt else None,
                max_rows=effective_max,
            )
        elif system_type == "successfactors":
            if target.source.endswith("*"):  # a family (Goal_* is every goal plan): each member read, rows stacked
                parts = [self._extract_target(connector, system_type, replace(target, source=m), max_rows)
                         for m in self._sf_family(connector, target.source[:-1])]
                return pd.concat(parts, ignore_index=True) if parts else pd.DataFrame()
            # "nav/prop" fields read through $expand; a property the tenant or API user does not
            # have (SF 400 naming it) is dropped and the read retried, so one field never fails
            # the whole entity.
            fields = list(target.fields)
            while True:
                expand = sorted({f.split("/")[0] for f in fields if "/" in f})
                try:
                    return connector.read_entity_set(
                        target.source,
                        select=fields or None,
                        filter_expr=target.filter,
                        top=effective_max,
                        from_date=target.from_date,
                        **({"expand": expand} if expand else {}),
                    )
                except Exception as e:
                    bad = _bad_property(e, target.source)
                    if bad not in fields or len(fields) == 1:
                        raise
                    logger.warning(f"{target.source}: dropping {bad} from $select ({e})")
                    fields.remove(bad)
        elif system_type in ("s4hana_cloud", "btp"):
            # OData V4 (S/4HANA Cloud, BTP) has no fromDate param; from_date is SF-only.
            return connector.read_entity_set(
                target.source,
                select=target.fields if target.fields else None,
                filter_expr=target.filter,
                top=effective_max,
            )
        elif system_type in ("concur", "ariba"):
            return connector.read_entity_set(target.source, select=target.fields or None)

        return pd.DataFrame()

    # -- Config Load (read-only snapshot + flow derivation) ---------------------

    def load_config(self, system_id: str, load_id: str,
                    progress: Optional[Callable[[int, int, str], None]] = None) -> dict:
        """Read the system's configuration through ``connector.load_config()``, store it as a ``config_loads``
        snapshot (role from the system; origin connection, or best_practice for a type with no config API),
        read the change history (ABAP) and derive the process flows.
        Read only; never writes to SAP. Returns the stored summary."""
        from sap.config_loader import ABAP_TYPES, not_available_history, read_history

        system_row = self._load_system(system_id)
        params = self._build_connection_params(system_row)
        system_type = params["system_type"]
        connector = self._get_connector(system_type, params)
        try:
            snap = connector.load_config(system_type, progress)
            snap.system_id = system_id
            history = None
            if system_type in ABAP_TYPES:
                loaded = sorted(o for o, st in snap.objects.items() if st.state == "loaded")
                history = read_history(connector, loaded)
            else:
                history = not_available_history("change history is read from DBTABLOG, which only ABAP systems have")
        finally:
            connector.close()

        from api.services.config_pairing import with_baseline, write_drift

        snap, origin = with_baseline(snap, system_type)  # no config API: store the SAP standard baseline

        derivation = None
        if system_type in ("ecc", "s4hana_onprem") and snap.items:
            try:
                from api.services.config_intelligence.process_flow_derivation import derive_model
                doc = derive_model(snap.frames(), system_type)
                if doc.source == "config":
                    derivation = doc.model_dump(mode="json")
            except Exception as e:  # derivation never costs the load
                logger.warning(f"Flow derivation after config load failed: {e}")

        objects = [o.as_dict() for o in snap.objects.values()]
        self.session.execute(
            text("UPDATE config_loads SET status = 'completed', origin = :origin, objects = CAST(:o AS jsonb), "
                 "history = CAST(:h AS jsonb), derivation = CAST(:d AS jsonb), finished_at = now() "
                 "WHERE id = :lid AND tenant_id = :tid"),
            {"origin": origin, "o": json.dumps(objects), "h": json.dumps(history),
             "d": json.dumps(derivation) if derivation else None, "lid": load_id, "tid": self.tenant_id})
        # a retried task reruns this load: replace its items instead of doubling them
        self.session.execute(text("DELETE FROM config_items WHERE load_id = :lid AND tenant_id = :tid"),
                             {"lid": load_id, "tid": self.tenant_id})
        rows = [{"tid": self.tenant_id, "lid": load_id, "obj": i.object, "key": i.key,
                 "vals": json.dumps(i.values, default=str)} for i in snap.items]
        for n in range(0, len(rows), 2000):
            self.session.execute(
                text("INSERT INTO config_items (tenant_id, load_id, object, key, \"values\") "
                     "VALUES (:tid, :lid, :obj, :key, CAST(:vals AS jsonb))"), rows[n:n + 2000])
        # The value-list rules read their live reference values from config_snapshots
        # (source='live'), not from config_items. Write the loaded frames there too, so a
        # config load feeds the referential/exists checks (T141 material types, T005
        # countries, T024D MRP controllers …) instead of those rules skipping as
        # not_evaluable and silently inflating the DQS.
        for table_name, frame in snap.frames().items():
            data = frame.to_dict(orient="records")
            self.session.execute(
                text("""
                    INSERT INTO config_snapshots
                        (id, tenant_id, system_id, module, config_table,
                         config_data, record_count, source, synced_at)
                    VALUES
                        (gen_random_uuid(), :tid, :sid, :mod, :tbl,
                         CAST(:data AS jsonb), :cnt, 'live', now())
                    ON CONFLICT (tenant_id, system_id, module, config_table)
                    DO UPDATE SET config_data = CAST(:data AS jsonb),
                                  record_count = :cnt, source = 'live', synced_at = now()
                """),
                {"tid": self.tenant_id, "sid": system_id, "mod": "*", "tbl": table_name,
                 "data": json.dumps(data, default=str), "cnt": len(data)},
            )
        # Commit the load, its items and the reference snapshots before computing drift:
        # the drift diff full-outer-joins two loads' config_items on (object, key), which is
        # quadratic in the item count once a load covers the full ~394-table reference set
        # (~714k items) — it must never delay or roll back the load itself.
        self.session.commit()
        try:
            write_drift(self.session, str(self.tenant_id), system_id, load_id)
            self.session.commit()
        except Exception as e:  # drift is a report; it never costs the load
            logger.warning(f"config drift for load {load_id} failed: {e}")
            self.session.rollback()
        else:  # owners of the objects whose rules depend on what changed are told; those objects are re-scored
            from api.services.drift_alerts import process_safe
            process_safe(self.session, str(self.tenant_id), system_id, str(load_id), "config_load")
        return {"load_id": load_id, "system_type": system_type, "objects": snap.summary(), "items": len(rows),
                "origin": origin, "flows_derived": derivation is not None,
                "table_logging_off": bool(history.get("table_logging_off"))}

    # -- Config Sync -----------------------------------------------------------

    def sync_config(self, system_id: str, modules: list[str]) -> dict:
        """Sync SPRO/FO config for specified modules.

        Live rows always win. A failed or empty live read never overwrites a
        previous live snapshot; the SAP-standard baseline is only stored when
        no snapshot exists yet, and it is labelled ``baseline``. The system's
        ``config_sync_status`` reports what actually happened:
        ``synced`` (all live), ``partial`` (some baseline), ``failed``.
        """
        system_row = self._load_system(system_id)
        params = self._build_connection_params(system_row)
        system_type = params["system_type"]
        results = {}
        live = baseline = 0
        connection_failed = False
        # live snapshots replaced in this sync are diffed into config_drift_log under this id (drift alerts)
        self._drift_run, self._drift_rows = str(uuid.uuid4()), 0

        for module in modules:
            targets = get_extraction_targets(system_type, module, include_config=True)
            config_targets = [t for t in targets if t.is_config]
            module_result: dict[str, Any] = {"tables_synced": 0, "tables_baseline": 0, "errors": []}

            try:
                connector = self._get_connector(system_type, params)
                try:
                    for target in config_targets:
                        try:
                            df = self._extract_target(connector, system_type, target, max_rows=10000)
                            if not df.empty:
                                self._store_config_snapshot(system_id, module, target.source, df, "live")
                                module_result["tables_synced"] += 1
                                continue
                            module_result["errors"].append(f"{target.source}: live read returned no rows")
                        except Exception as e:
                            logger.warning(f"Config read failed for {target.source}: {e}")
                            module_result["errors"].append(f"{target.source}: {str(e)[:100]}")
                        if self._store_baseline_snapshot(system_id, module, target.source, system_type):
                            module_result["tables_baseline"] += 1
                finally:
                    connector.close()
            except Exception as e:
                logger.error(f"Config sync connection failed: {e}")
                connection_failed = True
                module_result["errors"].append(f"connection: {str(e)[:200]}")
                for target in config_targets:
                    if self._store_baseline_snapshot(system_id, module, target.source, system_type):
                        module_result["tables_baseline"] += 1

            live += module_result["tables_synced"]
            baseline += len(config_targets) - module_result["tables_synced"]
            results[module] = module_result

        if connection_failed and live == 0:
            status = "failed"
        elif baseline or connection_failed:
            status = "partial"
        else:
            status = "synced"
        self.session.execute(
            text("UPDATE sap_systems SET config_last_synced_at = now(), "
                 "config_sync_status = :st WHERE id = :sid"),
            {"sid": system_id, "st": status},
        )
        self.session.commit()
        if self._drift_rows:
            from api.services.drift_alerts import process_safe
            process_safe(self.session, str(self.tenant_id), system_id, self._drift_run, "config_sync")
        self._drift_run = None
        return {"status": status, "modules": results}

    def _store_config_snapshots(self, system_id: str, module: str,
                                config_frames: dict[str, pd.DataFrame]):
        for table_name, df in config_frames.items():
            self._store_config_snapshot(system_id, module, table_name, df, "live")

    def _store_config_snapshot(self, system_id: str, module: str,
                               table_name: str, df: pd.DataFrame, source: str):
        data = df.to_dict(orient="records")
        if source == "live" and (drift_run := getattr(self, "_drift_run", None)):
            prev = self.session.execute(text(
                "SELECT config_data, source FROM config_snapshots WHERE tenant_id = :tid AND system_id = :sid "
                "AND module = :mod AND config_table = :tbl"),
                {"tid": self.tenant_id, "sid": system_id, "mod": module, "tbl": table_name}).fetchone()
            if prev is not None and prev[1] == "live":  # a first live read after the baseline is not drift
                from api.services.drift_alerts import log_snapshot_drift
                self._drift_rows += log_snapshot_drift(
                    self.session, str(self.tenant_id), drift_run, module, table_name,
                    list(prev[0] or []), json.loads(json.dumps(data, default=str)))
        self.session.execute(
            text("""
                INSERT INTO config_snapshots
                    (id, tenant_id, system_id, module, config_table,
                     config_data, record_count, source, synced_at)
                VALUES
                    (gen_random_uuid(), :tid, :sid, :mod, :tbl,
                     CAST(:data AS jsonb), :cnt, :src, now())
                ON CONFLICT (tenant_id, system_id, module, config_table)
                DO UPDATE SET config_data = CAST(:data AS jsonb),
                              record_count = :cnt, source = :src, synced_at = now()
            """),
            {"tid": self.tenant_id, "sid": system_id, "mod": module,
             "tbl": table_name, "data": json.dumps(data), "cnt": len(data),
             "src": source},
        )
        self.session.commit()

    def _store_baseline_snapshot(self, system_id: str, module: str, table_name: str,
                                 system_type: str) -> bool:
        """Store the SAP-standard baseline for this system type if no snapshot exists.

        Returns True when a baseline row is (or already was) the stored value.
        """
        from sap.baseline_config import BASELINE_CONFIG
        data = BASELINE_CONFIG.get(baseline_key(system_type), {}).get(module, {}).get(table_name)
        if data is None:
            return False
        self.session.execute(
            text("""
                INSERT INTO config_snapshots
                    (id, tenant_id, system_id, module, config_table,
                     config_data, record_count, source, synced_at)
                VALUES
                    (gen_random_uuid(), :tid, :sid, :mod, :tbl,
                     CAST(:data AS jsonb), :cnt, 'baseline', now())
                ON CONFLICT (tenant_id, system_id, module, config_table) DO NOTHING
            """),
            {"tid": self.tenant_id, "sid": system_id, "mod": module,
             "tbl": table_name, "data": json.dumps(data), "cnt": len(data)},
        )
        self.session.commit()
        return True

    # -- Health Check ----------------------------------------------------------

    def health_check(self, system_id: str) -> dict:
        """Test connection and update health status."""
        system_row = self._load_system(system_id)
        params = self._build_connection_params(system_row)
        system_type = params["system_type"]

        try:
            connector = self._get_connector(system_type, params)
            try:
                healthy = connector.ping()
            finally:
                connector.close()

            status = "healthy" if healthy else "degraded"
            message = "Connection successful" if healthy else "Ping failed"
            self._update_health(system_id, status, message, reset_failures=True)
            return {"connected": healthy, "status": status, "message": message}

        except SAPConnectorError as e:
            from api.services.sign_in import failure_status
            status = failure_status(str(e))  # refused credentials (401, logon, token) or unreachable
            self._update_health(system_id, status, str(e)[:200], reset_failures=False)
            return {"connected": False, "status": status, "message": str(e)[:200]}
        finally:
            for key in ("password", "client_secret", "api_key", "private_key"):
                if key in params:
                    params[key] = ""

    def _update_health(self, system_id: str, status: str, message: str,
                       reset_failures: bool):
        if reset_failures:
            self.session.execute(
                text("UPDATE sap_systems SET health_status = :s, "
                     "health_message = :m, last_health_check = now(), "
                     "consecutive_failures = 0 WHERE id = :sid"),
                {"s": status, "m": message, "sid": system_id},
            )
        else:
            self.session.execute(
                text("UPDATE sap_systems SET health_status = :s, "
                     "health_message = :m, last_health_check = now(), "
                     "consecutive_failures = consecutive_failures + 1 "
                     "WHERE id = :sid"),
                {"s": status, "m": message, "sid": system_id},
            )
        self.session.commit()
        invalidate_tenant_cache(str(self.tenant_id), "attention")  # a connection signal changed

    # -- Helpers ---------------------------------------------------------------

    def _load_system(self, system_id: str):
        result = self.session.execute(
            text("SELECT * FROM sap_systems WHERE id = :sid AND tenant_id = :tid"),
            {"sid": system_id, "tid": self.tenant_id},
        )
        row = result.fetchone()
        if not row:
            raise SAPConnectorError(f"System {system_id} not found")
        return row

    def get_available_modules_for_system(self, system_id: str) -> list[dict]:
        """Return modules available for a system based on its type."""
        system_row = self._load_system(system_id)
        modules = get_available_modules(system_row.system_type)

        result = self.session.execute(
            text("SELECT module, enabled, last_synced_at, last_sync_status, "
                 "row_count, config_synced FROM system_module_map "
                 "WHERE tenant_id = :tid AND system_id = :sid"),
            {"tid": self.tenant_id, "sid": system_id},
        )
        status_map = {
            r[0]: {"enabled": r[1], "last_synced_at": str(r[2]) if r[2] else None,
                    "last_sync_status": r[3], "row_count": r[4],
                    "config_synced": r[5]}
            for r in result.fetchall()
        }

        preview: dict[str, list[dict]] = {}
        for p in preview_sources(system_row.system_type):
            preview.setdefault(p["module"], []).append({"source": p["source"], "reason": p["reason"]})

        return [
            {
                "module": m,
                "system_type": system_row.system_type,
                **status_map.get(m, {"enabled": True, "last_synced_at": None,
                                      "last_sync_status": None, "row_count": 0,
                                      "config_synced": False}),
                "preview_sources": preview.get(m, []),
            }
            for m in modules
        ]


def _sf_label_picklists(edmx, frames, coverage, sources, options, records, null_rules, locale=None) -> None:
    """Each picklist-coded column of the SF canonical tables, through the picklist the tenant's $metadata
    declares on its source property (sap:picklist; the dictionary's name when the tenant declares none):
    option ids decoded to external codes, the code's label beside it (<col>_LABEL) in the tenant's default
    language, and <col>_LABEL_FALLBACK naming the locale the text came from when that language has none.
    Adds PICKLIST_LABEL (every option in every tenant locale, with its fallback) and LOCALE_COVERAGE (share of
    labels filled per locale, per picklist and per label-bearing table)."""
    from sap.successfactors import (catalogue, default_locale, label_rows, locale_coverage, locales, option_labels,
                                    pick_label, picklist_of)

    cat = catalogue(edmx)
    labels = option_labels(records)
    # no declared picklist: a code whose labels agree in every picklist still gets them
    seen: dict[str, list[dict]] = {}
    for codes in labels.values():
        for code, lab in codes.items():
            seen.setdefault(code, []).append(lab)
    common = {c: v[0] for c, v in seen.items() if all(x == v[0] for x in v)}
    # the label asked for (the system's locale override, else its default language); any other source is flagged
    locale = locale or default_locale(labels) or "defaultValue"
    for table, cols in sources.items():
        df = frames.get(table)
        for col, ent, prop, dict_pl in cols:
            if df is None or col not in df.columns:
                continue
            declared = picklist_of(cat, ent, prop)
            pl = declared or dict_pl
            if not pl:
                continue
            # legacy-picklist fields return the option id; rules and picklists speak external codes
            opts = options.get(pl) or (None if declared else options.get(""))
            if opts:
                df[col] = df[col].map(lambda v: opts.get(str(v).strip(), v) if v is not None else v)
            code_labels = labels.get(pl) or (None if declared else common)
            if not code_labels:
                continue
            got = df[col].map(lambda v: pick_label(code_labels.get(str(v).strip(), {}), locale)
                              if v is not None and v == v else (None, None))
            df[f"{col}_LABEL"] = got.map(lambda x: x[0])
            df[f"{col}_LABEL_FALLBACK"] = got.map(lambda x: x[1] if x[1] != locale else None)
    locs = sorted(set(locales(cat)) | {loc for codes in labels.values() for lab in codes.values() for loc in lab
                                         if loc != "defaultValue"})
    if labels:
        frames["PICKLIST_LABEL"] = pd.DataFrame(label_rows(labels, locs)).rename(columns=lambda c: f"PICKLIST_LABEL.{c}")
        coverage.append({"table": "PICKLIST_LABEL", "status": "live", "rows": len(frames["PICKLIST_LABEL"]),
                         "picklists": len(labels), "locales": locs, "default_locale": locale})
    matrix = locale_coverage(labels, frames, locs, null_rules)
    if matrix:
        frames["LOCALE_COVERAGE"] = pd.DataFrame(matrix).rename(columns=lambda c: f"LOCALE_COVERAGE.{c}")
        coverage.append({"table": "LOCALE_COVERAGE", "status": "live", "rows": len(matrix), "locales": locs})


def unique_option_codes(options: dict[str, dict[str, str]]) -> dict[str, str]:
    """optionId -> externalCode across every picklist, keeping only ids that map to exactly one code."""
    seen: dict[str, set[str]] = {}
    for opts in options.values():
        for oid, code in opts.items():
            seen.setdefault(oid, set()).add(code)
    return {oid: next(iter(c)) for oid, c in seen.items() if len(c) == 1}
