"""The one LLM gate (llm/gate.py, security review M1): every model call goes through llm.provider.invoke_gated, a
prompt carrying a record value is never sent, and every call is logged without its text. Synthetic values only."""
from __future__ import annotations

import ast
import asyncio
import logging
import pathlib

import pytest

from llm import gate, provider

ROOT = pathlib.Path(__file__).resolve().parents[1]
SCANNED = ("api", "agents", "workers", "llm", "checks", "sap", "scripts")

# Methods that call a LangChain model; only llm/provider.invoke_gated may use them on a model.
MODEL_CALLS = {"invoke", "ainvoke", "batch", "abatch", "stream", "astream", "astream_events",
               "with_structured_output", "bind_tools"}
# (file, "receiver.method") calls of those names that are not a model: LangGraph, columnar readers, HTTP bodies.
NOT_A_MODEL = {("agents/orchestrator.py", "graph.ainvoke")}
NOT_A_MODEL_ANYWHERE = {"columnar.stream", "resp.stream"}
SDK_MODULES = ("langchain_anthropic", "langchain_openai", "langchain_ollama", "langchain_google_genai",
               "langchain_community", "anthropic", "openai", "ollama", "google.generativeai", "litellm")
MODEL_HTTP_PATHS = ("/api/chat", "/api/generate", "/chat/completions", "/v1/messages", "/v1/completions")


def _sources() -> list[tuple[str, ast.Module]]:
    out = []
    for top in SCANNED:
        for path in sorted((ROOT / top).rglob("*.py")):
            out.append((path.relative_to(ROOT).as_posix(), ast.parse(path.read_text(encoding="utf-8"))))
    return out


def _receiver(node: ast.Attribute) -> str:
    v = node.value
    name = v.id if isinstance(v, ast.Name) else v.attr if isinstance(v, ast.Attribute) else type(v).__name__
    return f"{name}.{node.attr}"


def test_no_module_calls_a_model_without_the_gate() -> None:
    bad = []
    for rel, tree in _sources():
        for node in ast.walk(tree):
            if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute) and node.func.attr in MODEL_CALLS:
                call = _receiver(node.func)
                if rel == "llm/provider.py" or (rel, call) in NOT_A_MODEL or call in NOT_A_MODEL_ANYWHERE:
                    continue
                bad.append(f"{rel}:{node.lineno} {call}()")
            if rel != "llm/provider.py" and isinstance(node, (ast.Import, ast.ImportFrom)):
                names = [a.name for a in node.names] if isinstance(node, ast.Import) else [node.module or ""]
                bad += [f"{rel}:{node.lineno} imports {n}" for n in names
                        if n.split(".")[0] in {m.split(".")[0] for m in SDK_MODULES} and n != "langchain_core.messages"]
            if (rel not in ("llm/provider.py", "llm/gate.py") and isinstance(node, ast.Constant)
                    and isinstance(node.value, str) and any(p in node.value for p in MODEL_HTTP_PATHS)):
                bad.append(f"{rel}:{node.lineno} model HTTP path {node.value!r}")
    assert not bad, "model called outside llm.provider.invoke_gated:\n" + "\n".join(bad)


def test_provider_calls_the_model_in_one_place_after_the_gate() -> None:
    tree = ast.parse((ROOT / "llm/provider.py").read_text(encoding="utf-8"))
    calls = [(fn.name, n) for fn in ast.walk(tree) if isinstance(fn, ast.FunctionDef)
             for n in ast.walk(fn) if isinstance(n, ast.Call) and isinstance(n.func, ast.Attribute)
             and n.func.attr in MODEL_CALLS]
    assert [name for name, _ in calls] == ["invoke_gated"]
    fn = next(f for f in ast.walk(tree) if isinstance(f, ast.FunctionDef) and f.name == "invoke_gated")
    order = [n.func.attr for n in ast.walk(fn) if isinstance(n, ast.Call) and isinstance(n.func, ast.Attribute)
             and n.func.attr in ("check", "invoke")]
    assert order[0] == "check" and "invoke" in order
    # every safe_* helper goes through invoke_gated
    for name in ("safe_invoke", "safe_invoke_batch", "safe_ainvoke", "test_llm_connection"):
        f = next(x for x in tree.body if isinstance(x, (ast.FunctionDef, ast.AsyncFunctionDef)) and x.name == name)
        assert any(isinstance(n, ast.Name) and n.id == "invoke_gated" for n in ast.walk(f)), name


# ── the deterministic check ──

RAW = {
    "e-mail address": "anna.muller@zebratron.example",
    "IBAN": "DE89370400440532013000",
    "key, ID or account number (9 or more digits)": "0000100023",
}


@pytest.mark.parametrize("kind,value", RAW.items())
def test_record_value_shapes_are_found_in_any_prompt_form(kind: str, value: str) -> None:
    for text in (f"Customer {value} failed", f'{{"KUNNR": "{value}"}}', f"key={value}.", f"[{value}]"):
        assert gate.raw_values(text) == [kind], text
    assert gate.raw_values(gate.prompt_text([{"role": "user", "content": f"x {value}"}])) == [kind]


@pytest.mark.parametrize("text", [
    "rows=400000 blank=12 distinct=3981 length=10-10 masks=['9999999999', 'AA9999999999999999999', 'aaaa.aaa@aaaa.aa']",
    "DQS 71.4 on 2026-12-31, 12 critical, 35% pass rate, total 1,500,000,000.00",
    "check_id MM_MARA_0001 on LFA1.STCD1 (shape withheld), version 550e8400-e29b-41d4-a716-446655440000",
    "Business Partner readiness for Material Master: Anna-style names are not values",
    "value 12345678 is eight digits, 123456789.5 is an aggregate",
])
def test_counts_shapes_and_prose_pass(text: str) -> None:
    assert gate.raw_values(text) == []


def test_records_on_premises_only_for_the_on_premises_client() -> None:
    gate.check("KUNNR 0000100023", caller="api.services.aletheia_extract", records_on_premises=True)
    with pytest.raises(gate.RawValueRefused):
        gate.check("anything", caller="api.services.assistant", records_on_premises=True)


# ── the helpers: refused prompts are never sent, clean ones are, and each call is logged without its text ──

class _Model:
    model = "fake-model"

    def __init__(self) -> None:
        self.prompts: list = []

    def invoke(self, messages):
        self.prompts.append(messages)
        return type("R", (), {"content": "READY"})()


@pytest.fixture(autouse=True)
def _llm_on(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("LLM_PROVIDER", "anthropic")
    monkeypatch.setattr(provider, "_cb_failure_count", 0)
    monkeypatch.setattr(provider, "_cb_opened_at", None)
    monkeypatch.setattr(gate, "_audit_refusal", lambda *a: None)


def _all_helpers(model: _Model, prompt):
    return [
        provider.safe_invoke(model, prompt, timeout_seconds=5),
        provider.safe_invoke_batch(model, [prompt], timeout_seconds=5)[0],
        asyncio.run(provider.safe_ainvoke(model, prompt, timeout_seconds=5)),
    ]


def test_a_prompt_with_a_record_value_is_never_sent(caplog: pytest.LogCaptureFixture) -> None:
    m = _Model()
    prompt = [{"role": "user", "content": "Explain why vendor 0000100023 fails"}]
    with caplog.at_level(logging.INFO, logger="meridian.llm.gate"):
        assert _all_helpers(m, prompt) == [None, None, None]
    assert m.prompts == []
    assert provider._cb_failure_count == 0  # a refusal is not a model failure
    refused = [r.getMessage() for r in caplog.records if "refused" in r.getMessage()]
    assert len(refused) == 3 and all("caller=tests.test_llm_gate" in r and "sha256=" in r for r in refused)
    assert not any("0000100023" in r.getMessage() for r in caplog.records)


def test_a_clean_prompt_is_sent_and_logged(caplog: pytest.LogCaptureFixture) -> None:
    m = _Model()
    with caplog.at_level(logging.INFO, logger="meridian.llm.gate"):
        assert _all_helpers(m, "rows=12 blank=0 distinct=4") == ["READY"] * 3
    assert len(m.prompts) == 3
    sent = [r.getMessage() for r in caplog.records if "verdict=sent" in r.getMessage()]
    assert len(sent) == 3 and all("model=fake-model" in s and "rows=12" not in s for s in sent)


def test_invoke_gated_raises_before_the_model_is_called() -> None:
    m = _Model()
    with pytest.raises(gate.RawValueRefused):
        provider.invoke_gated(m, "mail anna.muller@zebratron.example")
    assert m.prompts == []
    assert provider.invoke_gated(m, "ok") == "READY"


def test_a_mock_model_is_named_without_recursion() -> None:
    from unittest.mock import MagicMock

    m = MagicMock()
    m.invoke.return_value = type("R", (), {"content": "ok"})()
    assert provider.invoke_gated(m, "rows=1") == "ok"
    assert provider._model_name(m) == "MagicMock"
