"""The separate SAP write credential of a system (table system_write_credentials, migration 268).

Meridian holds two credentials per SAP system. The read credential (sap_systems.username, system_credentials and the
sealed OAuth fields of sap_systems) extracts and analyses and is never used for a write. The write credential is a
second technical user, with the write and load roles of docs/sap/authorisations.md, and is used only inside the
live-write gate (api/services/live_write_gate.py ``opened``) for write-back, BAPI calls, S/4HANA Cloud and cloud
loads, the SuccessFactors move and, as its staging part, SQL into the Migration Cockpit's SAP HANA staging schema. A
system without one is refused every live write (``NO_WRITE_CREDENTIAL``).

The secrets are one JSON object sealed with the deployment data key MERIDIAN_DATA_KEY (``crypto.encrypt_api_key``;
the legacy jwt-derived key only on a deployment without one, like every other sealed secret), and
``crypto.reseal_all`` moves them to a new data key. They are opened only by ``write_params``, at send time.
"""
from __future__ import annotations

import json
from typing import Any, Optional

from sqlalchemy import text

from sap.base import rfc_route_params

RFC_TYPES = ("ecc", "s4hana_onprem", "ewm")
# the secrets a write credential may hold for the SAP connection; staging_password is the staging schema user's
SECRET_KEYS = ("password", "client_id", "client_secret", "private_key", "api_key")
STAGING_SECRET = "staging_password"
# connection fields that carry an identity: none of them is ever taken from the read credential for a write
IDENTITY = ("user", "username", "password", "client_id", "client_secret", "private_key", "api_key")

NO_WRITE_CREDENTIAL = ("The target system has no write credential: Meridian writes to SAP only with a separate write "
                       "user, never with the extraction user. An administrator sets it on the system page (Systems, "
                       "write credential); nothing was sent.")
NO_STAGING_WRITE = ("The target system's write credential has no staging schema user: SQL into the Migration "
                    "Cockpit's staging schema uses a separate write user of its own. An administrator sets it on the "
                    "system page (Systems, write credential); nothing was sent.")
UNREADABLE = ("The target system's write credential cannot be opened with this server's data key "
              "(MERIDIAN_DATA_KEY). An administrator sets it again on the system page; nothing was sent.")


def needed_secrets(system_type: str, auth_type: Optional[str]) -> tuple[str, ...]:
    """The secrets a connection of this type and authentication sends (the read and the write credential alike)."""
    if system_type in RFC_TYPES or auth_type == "basic":
        return ("password",)
    if system_type == "successfactors" and auth_type in ("oauth2_saml", "oauth2_saml_idp"):
        return ("client_id", "private_key")
    return ("client_id", "client_secret", "api_key") if system_type == "ariba" else ("client_id", "client_secret")


def needs_username(system_type: str, auth_type: Optional[str]) -> bool:
    """Whether the connection logs on as a named user: RFC, basic, and the SuccessFactors SAML API user id."""
    return system_type in RFC_TYPES or auth_type in ("basic", "oauth2_saml", "oauth2_saml_idp")


def seal(secrets: dict[str, str], jwt_plain: str) -> str:
    from api.services.crypto import encrypt_api_key

    return encrypt_api_key(json.dumps({k: v for k, v in secrets.items() if v}, sort_keys=True), jwt_plain)


def open_sealed(sealed: str, jwt_plain: str) -> Optional[dict[str, str]]:
    """The secrets, or None when the value cannot be opened with the data key (or the legacy key)."""
    from api.services.crypto import decrypt_api_key

    plain = decrypt_api_key(sealed or "", jwt_plain)
    if not plain:
        return None
    try:
        got = json.loads(plain)
    except ValueError:
        return None
    return {str(k): str(v) for k, v in got.items()} if isinstance(got, dict) else None


_ROW_SQL = ("SELECT username, staging_user, secret_sealed, set_by_email, rotated_at FROM system_write_credentials "
            "WHERE system_id = CAST(:s AS uuid) AND tenant_id = CAST(:t AS uuid)")


def stored_row(session: Any, tenant_id: str, system_id: Any) -> Optional[dict]:
    """The stored row, still sealed (sync session or connection)."""
    row = session.execute(text(_ROW_SQL), {"s": str(system_id), "t": str(tenant_id)}).mappings().first()
    return dict(row) if row else None


def write_params(session: Any, tenant_id: str, system_id: Any, credential: str = "sap") -> dict:
    """The connection parameters a live write uses: the system's endpoint as extraction builds it
    (ConnectivityManager._build_connection_params), every identity field taken out, and the write credential put in.
    ``credential="staging"`` gives {staging_user, staging_password} for the staging schema instead. Raises
    LiveWriteRefused (409, code ``credential``) when there is none or it cannot be opened."""
    from api.services.connectivity_manager import ConnectivityManager
    from api.services.crypto import tenant_jwt_secret_sync
    from api.services.live_write_gate import LiveWriteRefused

    row = stored_row(session, tenant_id, system_id)
    if row is None:
        raise LiveWriteRefused(409, NO_WRITE_CREDENTIAL, "credential")
    if credential == "staging" and not (row["staging_user"] or "").strip():
        raise LiveWriteRefused(409, NO_STAGING_WRITE, "credential")
    secrets = open_sealed(row["secret_sealed"], tenant_jwt_secret_sync(session, tenant_id))
    if secrets is None:
        raise LiveWriteRefused(409, UNREADABLE, "credential")
    if credential == "staging":
        if not secrets.get(STAGING_SECRET):
            raise LiveWriteRefused(409, NO_STAGING_WRITE, "credential")
        return {"staging_user": row["staging_user"].strip(), "staging_password": secrets[STAGING_SECRET]}
    sys_row = ConnectivityManager(session, tenant_id)._load_system(str(system_id))
    params = endpoint_params(sys_row)
    user = (row["username"] or "").strip()
    auth = getattr(sys_row, "auth_type", None)
    if (needs_username(sys_row.system_type, auth) and not user) or \
            any(not secrets.get(k) for k in needed_secrets(sys_row.system_type, auth)):
        raise LiveWriteRefused(409, NO_WRITE_CREDENTIAL, "credential")  # set for another authentication type
    params.update({k: secrets.get(k, "") for k in SECRET_KEYS})
    params["user"] = params["username"] = user
    params["system_type"] = sys_row.system_type
    return params


def endpoint_params(row: Any) -> dict:
    """Where a write goes, from a sap_systems row, with no identity in it: the same endpoint fields
    ConnectivityManager._build_connection_params gives extraction, built without opening a single read secret."""
    st = row.system_type
    get = (lambda k: getattr(row, k, None))
    params: dict[str, Any] = {"system_type": st, "interface_policy": get("interface_policy") or ""}
    if st in RFC_TYPES:
        params.update({"host": row.host, "client": row.client, "sysnr": row.sysnr,
                       "extraction_path": get("extraction_path") or "", "read_function": get("read_function") or ""})
        params.update(rfc_route_params(row))
        if st in ("s4hana_onprem", "ecc"):  # the Gateway, for OData writes on premise
            auth = get("auth_type")
            params.update({"base_url": get("base_url") or "", "token_url": get("token_url") or "",
                           "odata_auth": auth if auth in ("basic", "oauth2_client_credentials") else "basic"})
    else:
        params.update({"base_url": get("base_url") or "", "company_id": get("company_id") or "",
                       "auth_type": get("auth_type") or "basic", "token_url": get("token_url") or ""})
    return params


def rfc_params(params: dict) -> Any:
    """SAPConnectionParams for an RFC write from ``write_params`` (the callers that open the RFC connector
    themselves)."""
    from sap.base import SAPConnectionParams

    return SAPConnectionParams(host=params["host"], client=params.get("client") or "", sysnr=params.get("sysnr") or "",
                               user=params["user"], password=params.get("password") or "",
                               **rfc_route_params(params))
