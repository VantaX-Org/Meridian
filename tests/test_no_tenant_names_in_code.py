"""No one customer's SuccessFactors surface lives in code: the extract and the move read it from the tenant's
$metadata catalogue (sap.successfactors.catalogue). String literals in api/, sap/ and workers/ may not name a
custom MDF object (cust_<name>), a country member of a family, a numbered goal plan set or a customer.
Comments and docstrings may give examples; the dictionary YAML (not scanned) holds mapped sources."""
import ast
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SCANNED = ("api", "sap", "workers")
PATTERNS = {
    "custom MDF object": re.compile(r"\bcust_[A-Za-z0-9]"),
    "country member of a family": re.compile(
        r"\b(?:cust_)?(?:JobClassification|PaymentInformationDetailV3|PerGlobalInfo|FOJobClassLocal"
        r"|FOLegalEntityLocal|EmployeeTime|TimeType)(?!Country\b)[A-Z]{3}\b"),
    "numbered goal plan set": re.compile(r"\b(?:Dev|Team)?Goal_\d+\b"),
    "customer name": re.compile(r"(?i)\bkomatsu\b|\bKMT_|\bKMT\b"),
}


def _strings(tree: ast.AST):
    """String constants that are not docstrings, with their line."""
    docs = {id(n.body[0].value) for n in ast.walk(tree)
            if isinstance(n, (ast.Module, ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef))
            and n.body and isinstance(n.body[0], ast.Expr) and isinstance(n.body[0].value, ast.Constant)}
    for n in ast.walk(tree):
        if isinstance(n, ast.Constant) and isinstance(n.value, str) and id(n) not in docs:
            yield n.lineno, n.value


def test_no_tenant_specific_names_in_code():
    found = []
    for top in SCANNED:
        for path in sorted((ROOT / top).rglob("*.py")):
            for line, s in _strings(ast.parse(path.read_text(encoding="utf-8"))):
                found += [f"{path.relative_to(ROOT)}:{line}: {what}: {s[:80]!r}"
                          for what, rx in PATTERNS.items() if rx.search(s)]
    assert not found, "tenant-specific names in code:\n" + "\n".join(found)


def test_the_guard_catches_each_kind():
    src = 'A = ("cust_Thing", "PerGlobalInfoZAF", "Goal_9", "KMT_ROLE")\n"""cust_Doc and Goal_3 in a docstring"""'
    hits = {w for _, s in _strings(ast.parse(src)) for w, rx in PATTERNS.items() if rx.search(s)}
    assert hits == set(PATTERNS)
    assert not any(rx.search(s) for _, s in _strings(ast.parse('X = ("cust_*", "Goal_*", "JobClassificationCountry")'))
                   for rx in PATTERNS.values())


# A project's countries (excluded, in scope) are its policy (api/services/migration/move_policy.py, move_policies),
# never a literal in the move's code: a tuple, list or set of three-letter upper-case codes (ISO 3166 alpha-3
# shape) under api/services/migration is one project's country list.
COUNTRY_SCANNED = ("api/services/migration",)
_ALPHA3 = re.compile(r"^[A-Z]{3}$")


def _country_tuples(tree: ast.AST):
    for n in ast.walk(tree):
        if isinstance(n, (ast.Tuple, ast.List, ast.Set)) and n.elts and all(
                isinstance(e, ast.Constant) and isinstance(e.value, str) and _ALPHA3.match(e.value) for e in n.elts):
            yield n.lineno, [e.value for e in n.elts]


def test_no_country_code_tuples_in_the_move():
    found = [f"{p.relative_to(ROOT)}:{line}: {codes}" for top in COUNTRY_SCANNED
             for p in sorted((ROOT / top).rglob("*.py"))
             for line, codes in _country_tuples(ast.parse(p.read_text(encoding="utf-8")))]
    assert not found, "country lists in code (make them project policy):\n" + "\n".join(found)


def test_the_guard_catches_country_tuples():
    src = 'EXCLUDED = ("QQQ",)\nIN = ["QQA", "QQB"]\nS = {"QQC"}\nOK = ("A", "U")\nALSO_OK = ("QQQ", "Foundation")'
    assert [codes for _, codes in _country_tuples(ast.parse(src))] == [["QQQ"], ["QQA", "QQB"], ["QQC"]]
