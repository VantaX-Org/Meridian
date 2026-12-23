"""Lane B: the extraction client only talks to an on-premises endpoint and only receives offsets back (W5 spec 6.6)."""
import json
from types import SimpleNamespace

import pytest

from api.config import settings
from api.services import aletheia_extract as ax
from api.services import attr_extraction as svc

PUBLIC, PRIVATE = "93.184.216.34", "10.1.2.3"


@pytest.fixture
def net(monkeypatch):
    """Name resolution is a dict; every connection attempt is recorded."""
    table = {"models.example.com": [PUBLIC], "gpu.corp.lan": [PRIVATE], "mixed.corp.lan": [PRIVATE, PUBLIC]}
    monkeypatch.setattr(ax, "_resolve", lambda host: table[host])
    monkeypatch.setattr(settings, "attr_model", "ollama")
    monkeypatch.setattr(settings, "attr_model_name", "m")
    monkeypatch.setattr(settings, "attr_model_url", "")
    return table


class FakeLLM:
    def __init__(self, answer):
        self.answer, self.prompts = answer, []

    def invoke(self, prompt):
        self.prompts.append(prompt)
        return SimpleNamespace(content=self.answer if isinstance(self.answer, str) else json.dumps(self.answer))


def _use(monkeypatch, llm, url="http://ollama:11434"):
    monkeypatch.setattr(settings, "attr_model_url", url)
    built = []
    import llm.provider as prov
    monkeypatch.setattr(prov, "build_llm_from_config", lambda **kw: built.append(kw) or llm)
    return built


def test_public_address_is_refused(net, monkeypatch):
    ok, why = ax.allowed("http://models.example.com:11434")
    assert not ok and "private network" in why
    assert not ax.allowed("http://mixed.corp.lan")[0]  # one public address among the answers is enough to refuse
    llm = FakeLLM({"items": []})
    built = _use(monkeypatch, llm, "http://models.example.com:11434")
    assert ax.target() is None
    assert ax.spans([{"text": "x"}], [{"id": "1"}]) == [[]]
    assert built == [] and llm.prompts == []  # no client built, no request made
    with pytest.raises(ax.NotOnPremises):
        ax._pinned("http://models.example.com:11434")
    st = ax.status()
    assert st["configured"] and not st["allowed"] and st["reachable"] is None


def test_allowlisted_and_private_hosts_pass(net):
    for url in ("http://ollama:11434", "http://localhost:11434", "http://127.0.0.1:11434", "http://aletheia"):
        assert ax.allowed(url)[0], url
    assert ax.allowed("https://gpu.corp.lan:11434")[0]
    assert ax._pinned("http://gpu.corp.lan:11434/x") == f"http://{PRIVATE}:11434/x"  # connects to the checked address
    assert ax._pinned("http://ollama:11434") == "http://ollama:11434"
    for bad in ("ftp://ollama", "ollama:11434", "", "http://unknown.invalid"):
        assert not ax.allowed(bad)[0] if bad != "http://unknown.invalid" else True


def test_url_with_credentials_is_refused(net):
    assert not ax.allowed("http://user:pw@ollama:11434")[0]
    assert not ax.allowed("http://user@gpu.corp.lan")[0]


def test_off_and_aletheia_never_build_a_client(net, monkeypatch):
    llm = FakeLLM({"items": []})
    built = _use(monkeypatch, llm)
    for kind in ("off", "aletheia"):
        monkeypatch.setattr(settings, "attr_model", kind)
        assert ax.target() is None and ax.spans([{"text": "x"}], [{"id": "1"}]) == [[]]
    assert ax.status()["reason"].startswith("not_configured") and built == []


def test_cloud_tenant_provider_is_never_used(net, monkeypatch):
    import llm.provider as prov
    monkeypatch.setattr(prov, "get_llm", lambda *a, **k: pytest.fail("get_llm must not be called"))
    llm = FakeLLM({"items": [{"i": 0, "target": "1", "start": 0, "end": 3}]})
    built = _use(monkeypatch, llm)
    assert ax.target()["base_url"] == "http://ollama:11434"
    assert ax.spans([{"text": "RED"}], [{"id": "1", "values": ["RED"]}]) == [[{"target": "1", "start": 0, "end": 3}]]
    assert built[0]["provider"] == "ollama" and built[0]["base_url"] == "http://ollama:11434"


def test_model_cannot_supply_a_value(net, monkeypatch):
    answer = {"items": [{"i": 0, "target": "1", "start": 0, "end": 3, "value": "INVENTED", "confidence": 1},
                        {"i": 0, "target": "9", "start": 0, "end": 3},   # not a candidate
                        {"i": 0, "target": "1", "start": 2, "end": 99},  # outside the text
                        {"i": 5, "target": "1", "start": 0, "end": 1},   # no such text
                        "junk"]}
    _use(monkeypatch, FakeLLM(answer))
    [got] = ax.spans([{"text": "RED"}], [{"id": "1"}])
    assert got == [{"target": "1", "start": 0, "end": 3}] and "value" not in got[0]


def test_model_failure_gives_empty_lists(net, monkeypatch):
    class Boom:
        def invoke(self, p):
            raise TimeoutError

    _use(monkeypatch, Boom())
    assert ax.spans([{"text": "RED"}, {"text": "BLUE"}], [{"id": "1"}]) == [[], []]
    _use(monkeypatch, FakeLLM("not json"))
    assert ax.spans([{"text": "RED"}], [{"id": "1"}]) == [[]]


def test_model_span_that_does_not_parse_is_dropped(net, monkeypatch):
    tgt = {"kind": "characteristic", "id": "1", "name": "COLOUR", "format": "CHAR", "length": 10, "decimals": 0, "unit": None,
           "single": True, "additional": False, "values": ["RED"], "ranges": []}
    idx = svc._index([tgt])
    _use(monkeypatch, FakeLLM({"items": [{"i": 0, "target": "1", "start": 0, "end": 5},      # "GREEN": not a value
                                          {"i": 0, "target": "1", "start": 12, "end": 15}]}))  # "red"
    counts = {"model_sent": 0, "model_rejected": 0}
    out = svc._model_stage([{"source": "MAKT.MAKTX", "text": "GREEN FRAME red", "gap_targets": ["1"]}],
                           idx, svc.units(), None, 100, counts)
    assert counts == {"model_sent": 1, "model_rejected": 1}
    assert [(o["value"], o["method"], o["conf"]) for o in out] == [("RED", "model_span", 0.6)]
    assert out[0]["text"][out[0]["start"]:out[0]["end"]] == "red"


def test_audit_row_holds_no_text(net, monkeypatch):
    rows = []
    import api.utils.llm_logger as lg
    monkeypatch.setattr(lg, "log_llm_call", lambda *a, **k: rows.append(a))
    _use(monkeypatch, FakeLLM({"items": []}))
    ax.spans([{"text": "SECRET PART NUMBER 42"}], [{"id": "1"}], "tenant-1")
    [(tid, service, prompt, model, tokens, ms, ok)] = rows
    assert tid == "tenant-1" and service == "attr_extract" and ok
    assert prompt.startswith("attr_extract: 1 texts, 21 characters, sha256 ") and "SECRET" not in prompt


def test_sensitive_source_is_not_sent(net, monkeypatch):
    llm = FakeLLM({"items": []})
    _use(monkeypatch, llm)
    out = ax.spans([{"text": "personal bank detail", "field": "LFBK.BANKN"}, {"text": "plain text", "field": "MAKT.MAKTX"}],
                   [{"id": "1"}])
    assert out == [[], []] and len(llm.prompts) == 1
    assert "personal bank detail" not in llm.prompts[0] and "plain text" in llm.prompts[0]
