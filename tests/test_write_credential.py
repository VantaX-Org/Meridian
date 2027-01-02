"""The write credential's endpoint, without a database (api/services/write_credential.py): a write goes to the same
endpoint extraction reads from, with no identity of the read credential in it, for every system type; and the
instance move's connection is built from the write parameters the gate hands over."""
from __future__ import annotations

from types import SimpleNamespace

import pytest

from api.services import write_credential as wc
from api.services.connectivity_manager import ConnectivityManager

TYPES = ("ecc", "s4hana_onprem", "ewm", "s4hana_cloud", "successfactors", "concur", "ariba", "btp", "fieldglass")


def _row(system_type: str) -> SimpleNamespace:
    return SimpleNamespace(
        id="00000000-0000-0000-0000-000000000001", system_type=system_type, interface_policy="released",
        host="h", client="100", sysnr="00", username="READER", extraction_path="odata", read_function="",
        saprouter="/H/r/S/3299/H/", snc_mode=True, snc_partnername="p:CN=X", snc_qop="3", snc_myname="",
        base_url="https://x.example", token_url="https://x.example/token", auth_type="oauth2_client_credentials",
        company_id="C1", client_id_encrypted="e", client_secret_encrypted="e", api_key_encrypted="e",
        private_key_encrypted="e")


@pytest.mark.parametrize("system_type", TYPES)
def test_the_write_endpoint_is_the_extraction_endpoint_without_an_identity(system_type, monkeypatch):
    monkeypatch.setattr("api.services.credential_store.decrypt_password", lambda t, e: "READ-SECRET")
    cm = ConnectivityManager.__new__(ConnectivityManager)
    cm.tenant_id = "t"
    monkeypatch.setattr(cm, "_get_encrypted_password", lambda sid: "e", raising=False)
    read = cm._build_connection_params(_row(system_type))
    write = wc.endpoint_params(_row(system_type))
    assert not set(write) & set(wc.IDENTITY)
    assert "READ-SECRET" not in write.values() and "READER" not in write.values()
    assert {k: v for k, v in read.items() if k not in wc.IDENTITY} == write


def test_the_move_connects_with_the_parameters_the_gate_hands_over(monkeypatch):
    from api.services.live_write_gate import LiveWriteRefused
    from workers.tasks import run_instance_move as w

    seen: list[dict] = []
    monkeypatch.setattr("api.services.connectivity_manager.connect_sap_system",
                        lambda st, p: seen.append(p) or "conn")
    connect = w._connector(None, "t", "sys")  # type: ignore[arg-type]
    assert connect({"system_type": "successfactors", "username": "sfwrite"}) == "conn"
    assert seen == [{"system_type": "successfactors", "username": "sfwrite"}]

    def refuse(st, p):  # type: ignore[no-untyped-def]
        raise RuntimeError("401 for user sfwrite password hunter2")
    monkeypatch.setattr("api.services.connectivity_manager.connect_sap_system", refuse)
    with pytest.raises(LiveWriteRefused) as e:
        w._connector(None, "t", "sys")({"system_type": "successfactors"})  # type: ignore[arg-type]
    assert e.value.code == "connect" and "hunter2" not in e.value.detail


def test_the_secrets_a_connection_sends_are_one_list_for_both_credentials():
    from api.routes import systems

    assert systems._needed_secrets is wc.needed_secrets
    assert wc.needed_secrets("ecc", None) == ("password",)
    assert wc.needed_secrets("successfactors", "oauth2_saml") == ("client_id", "private_key")
    assert wc.needed_secrets("ariba", "oauth2_client_credentials") == ("client_id", "client_secret", "api_key")
    assert wc.needs_username("successfactors", "oauth2_saml") and not wc.needs_username("s4hana_cloud", None)
