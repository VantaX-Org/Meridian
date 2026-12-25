from workers.tasks.process_evidence import stop_reason
from api.services.process_evidence import ERR_STOPPED


class _S:
    def __init__(self, row):
        self.row = row

    def execute(self, *a, **k):
        return self

    def fetchone(self):
        return self.row


def test_an_unreachable_system_names_the_sap_message():
    msg = stop_reason(_S(("unreachable", "RFC_CLOSED connection closed ")), "t", "s")
    assert msg == "The SAP system could not be reached: RFC_CLOSED connection closed"


def test_a_refused_logon_says_so():
    assert stop_reason(_S(("auth_failed", None)), "t", "s") == "The SAP system refused the logon"


def test_a_healthy_system_keeps_the_generic_message():
    assert stop_reason(_S(("ok", "fine")), "t", "s") == ERR_STOPPED
    assert stop_reason(_S(None), "t", "s") == ERR_STOPPED
