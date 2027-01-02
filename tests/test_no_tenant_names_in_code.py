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


# Every tracked file at the repository root ships with every clone, text or not: a Word, Excel or PowerPoint file is
# a zip of XML, a PDF holds its text in content streams. Their text is read and held to the customer-name pattern.
def _root_files() -> list[Path]:
    import subprocess
    out = subprocess.run(["git", "ls-files"], cwd=ROOT, capture_output=True, text=True, check=True).stdout
    return [ROOT / f for f in out.splitlines() if "/" not in f and (ROOT / f).is_file()]


def _text(path: Path) -> str:
    """The readable text of a file: office XML parts joined, PDF page text, anything else decoded as UTF-8."""
    import zipfile
    suffix = path.suffix.lower()
    if suffix in (".docx", ".xlsx", ".pptx", ".docm", ".xlsm"):
        with zipfile.ZipFile(path) as z:
            xml = " ".join(z.read(n).decode("utf-8", "ignore") for n in z.namelist() if n.endswith(".xml"))
        # Word splits a word across runs (<w:t>Koma</w:t><w:t>tsu</w:t>): read it both joined and spaced.
        return re.sub(r"<[^>]+>", "", xml) + " " + re.sub(r"<[^>]+>", " ", xml)
    if suffix == ".pdf":
        from pypdf import PdfReader
        return " ".join(page.extract_text() or "" for page in PdfReader(path).pages)
    return path.read_bytes().decode("utf-8", "ignore")


def test_no_customer_name_in_root_files():
    rx = PATTERNS["customer name"]
    found = [p.name for p in _root_files() if rx.search(_text(p))]
    assert not found, f"tracked root files name a customer (remove them from the tree): {found}"


def _pdf_with_text(path: Path, words: str) -> None:
    """A one-page PDF whose content stream draws ``words`` in Helvetica, written by hand."""
    stream = f"BT /F1 12 Tf 10 40 Td ({words}) Tj ET".encode()
    objs = [b"<< /Type /Catalog /Pages 2 0 R >>", b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
            b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 300 100] /Contents 4 0 R /Resources << /Font << /F1 5 0 R >> >> >>",
            b"<< /Length %d >>\nstream\n" % len(stream) + stream + b"\nendstream",
            b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>"]
    out, offsets = bytearray(b"%PDF-1.4\n"), []
    for i, o in enumerate(objs, 1):
        offsets.append(len(out))
        out += b"%d 0 obj\n" % i + o + b"\nendobj\n"
    xref = len(out)
    out += b"xref\n0 %d\n0000000000 65535 f \n" % (len(objs) + 1)
    out += b"".join(b"%010d 00000 n \n" % off for off in offsets)
    out += b"trailer\n<< /Size %d /Root 1 0 R >>\nstartxref\n%d\n%%%%EOF\n" % (len(objs) + 1, xref)
    path.write_bytes(bytes(out))


def test_the_root_scan_reads_office_and_pdf_text(tmp_path):
    import zipfile
    rx = PATTERNS["customer name"]
    docx = tmp_path / "spec.docx"
    with zipfile.ZipFile(docx, "w") as z:
        z.writestr("word/document.xml", "<w:p><w:t>Pilot at Koma</w:t><w:t>tsu</w:t></w:p>")
    assert rx.search(_text(docx))
    xlsx = tmp_path / "sheet.xlsx"
    with zipfile.ZipFile(xlsx, "w") as z:
        z.writestr("xl/sharedStrings.xml", "<si><t>KMT_ROLE</t></si>")
    assert rx.search(_text(xlsx))
    pdf = tmp_path / "deck.pdf"
    _pdf_with_text(pdf, "KMT_ROLE pilot")
    assert rx.search(_text(pdf))
    clean = tmp_path / "clean.pdf"
    _pdf_with_text(clean, "A generic pilot")
    assert not rx.search(_text(clean))
