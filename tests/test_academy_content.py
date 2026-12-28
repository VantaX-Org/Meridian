"""B5 acceptance: Academy course content and question bank (frontend/docs/academy)."""
from __future__ import annotations

import hashlib
import json
import re
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
AC = ROOT / "frontend" / "docs" / "academy"
APP = ROOT / "frontend" / "app" / "(app)"
TOURS = ROOT / "frontend" / "docs" / "guide" / "tours.json"

CAT = json.loads((AC / "catalogue.json").read_text(encoding="utf-8"))
CODES = sorted(p.stem for p in (AC / "courses").glob("*.json"))

# code: (modules, exam draw, time limit, validity months), spec 1.3
EXPECTED = {
    "MER-101": (6, 15, 30, 24), "MER-102": (4, 10, 20, 12), "VWR-110": (3, 10, 20, 24), "STW-201": (8, 15, 30, 24),
    "STW-202": (6, 15, 30, 24), "STW-203": (6, 15, 30, 24), "ENH-210": (5, 15, 30, 24), "CAP-220": (4, 10, 20, 24),
    "OWN-230": (5, 15, 30, 24), "LEAD-240": (7, 15, 30, 24), "ANA-250": (5, 15, 30, 24), "PRO-260": (6, 15, 30, 24),
    "BAS-270": (6, 15, 30, 24), "AUD-280": (6, 15, 30, 24), "ADM-290": (5, 15, 30, 24), "ADM-291": (7, 15, 30, 24),
    "MIG-300": (7, 15, 30, 24), "OBJ-310": (5, 10, 20, 24),
}
ROLES = {"platform_admin", "programme_lead", "data_steward", "data_owner", "analyst", "sap_basis", "auditor",
         "viewer", "process_analyst", "data_enhancer", "data_capturer", "ai_reviewer"}
# Real people, customers and companies must never appear. Demo personas only.
DENY = ["pankaj", "resh", "reshigan", "govender", "komatsu", "swatantra", "kgothatso", "kuda", "mmbatho", "brendin",
        "nigel", "lorraine", "antoinette", "louis du toit", "anglo", "herbal", "holland", "gonxt", "vanatax",
        "nxt jidoku", "kmp", "ksa"]
# Upper-case words that are not SAP identifiers. Any other upper-case word must exist in the repo's SAP sources.
GENERIC = set("""SAP S4 HANA ECC DQS CSV PDF XLSX API URL UI HR ID IDS FAQ AI OK PO SO GL CO PM QM PS MM SD FI HCM SSO
LLM CPU RAM TLS SQL RFC OData IT ERP BP MDM MDG DQ ETL SLA NOT AND OR TBD UAT BI ISO GDPR POPIA CC KPI MER VWR STW ENH CAP
OWN LEAD ANA PRO BAS AUD ADM MIG OBJ USD EUR ZAR UTC AM PM XML JSON HTTP HTTPS VPN SMTP SSL DB RLS DDIC ABAP BAPI IDOC
GUI WBS EAN UOM NA SF EC RCM ONB OK TM EWM WM MRP PDF IBAN VAT SKU ACL DNS LDAP SAML OIDC MFA CSRF API's""".split())

COURSES = {c: json.loads((AC / "courses" / f"{c}.json").read_text(encoding="utf-8")) for c in CODES}
QDOCS = {c: json.loads((AC / "questions" / f"{c}.json").read_text(encoding="utf-8")) for c in CODES}
CATC = {c["code"]: c for c in CAT["courses"]}


def _routes() -> list[re.Pattern]:
    out = []
    for p in APP.rglob("page.tsx"):
        rel = "/" + "/".join(p.relative_to(APP).parts[:-1])
        out.append(re.compile("^" + re.sub(r"\[[^/]+\]", "[^/]+", rel.rstrip("/") or "/") + "$"))
    return out


ROUTES = _routes()


def _sample(regex: str) -> str:
    """A concrete path that the task regex accepts, for matching against route patterns."""
    s = regex.strip("^$")
    s = re.sub(r"\(\?:[^)]*\)", "", s)
    s = s.replace("[^/]+", "x1").replace("[^/]*", "x1")
    return s.replace("\\", "")


def _texts(code: str):
    for m in COURSES[code]["modules"]:
        yield m["key"], m["title"]
        for o in m["objectives"]:
            yield m["key"], o
        yield m["key"], m["transcript_md"]
        yield m["key"], m["task"].get("instruction", "") + " " + m["task"].get("statement", "")
    for q in QDOCS[code]["questions"]:
        yield q["key"], q["prompt"]
        yield q["key"], q["explanation"]
        for o in q["options"]:
            yield q["key"], o["text"]


@pytest.fixture(scope="module")
def sap_words() -> set[str]:
    words: set[str] = set()
    for d, pats in (("sap", ("*.py", "*.yaml")), ("checks", ("*.py", "*.yaml")), ("docs", ("*.md",)),
                    ("frontend/docs/guide", ("*.md",)), ("api", ("*.py",)), ("frontend/ui", ("*.tsx",)),
                    ("frontend/lib", ("*.ts",))):
        for pat in pats:
            for f in (ROOT / d).rglob(pat):
                words.update(re.findall(r"\b[A-Z][A-Z0-9_]{2,}\b", f.read_text(encoding="utf-8", errors="ignore")))
    return words


def test_catalogue_complete():
    """All 18 courses, 101 modules, 303 check and 530 exam questions, paths per spec 1.2."""
    assert set(CODES) == set(EXPECTED) == set(CATC)
    assert sum(len(COURSES[c]["modules"]) for c in CODES) == 101
    qs = [q for c in CODES for q in QDOCS[c]["questions"]]
    assert sum(q["pool"] == "check" for q in qs) == 303
    assert sum(q["pool"] == "exam" for q in qs) == 530
    assert set(CAT["paths"]) == ROLES
    for role, rows in CAT["paths"].items():
        assert rows and rows[0]["code"] == "MER-101" and rows[1]["code"] == "MER-102", role
        assert all(r["code"] in EXPECTED for r in rows)
    steward = [r["code"] for r in CAT["paths"]["data_steward"] if r["required"]]
    assert steward == ["MER-101", "MER-102", "STW-201", "STW-202", "STW-203"]


@pytest.mark.parametrize("code", CODES)
def test_catalogue_entry(code):
    n, draw, limit, validity = EXPECTED[code]
    c = CATC[code]
    assert c["title"] and c["summary"] and c["kind"] in {"foundation", "role", "elective"}
    v = max(c["versions"], key=lambda x: x["version"])
    assert (v["questions_per_attempt"], v["time_limit_min"], v["validity_months"], v["pass_mark"]) == (draw, limit, validity, 80)
    assert len(COURSES[code]["modules"]) == n


@pytest.mark.parametrize("code", CODES)
def test_content_hash_matches_version(code):
    """Hash of course file plus question file, as the sync computes it; a pinned hash needs a version bump to change."""
    raw = (AC / "courses" / f"{code}.json").read_bytes() + (AC / "questions" / f"{code}.json").read_bytes()
    sha = hashlib.sha256(raw).hexdigest()
    v = max(CATC[code]["versions"], key=lambda x: x["version"])
    assert QDOCS[code]["course"] == code and QDOCS[code]["version"] == v["version"]
    assert COURSES[code]["code"] == code
    pinned = json.loads((AC / "content-hashes.json").read_text()) if (AC / "content-hashes.json").exists() else {}
    if pinned.get(code):
        assert pinned[code]["version"] != v["version"] or pinned[code]["sha256"] == sha, "content changed without a version bump"
    assert len(sha) == 64


@pytest.mark.parametrize("code", CODES)
def test_modules(code):
    mods = COURSES[code]["modules"]
    low = code.lower()
    for i, m in enumerate(mods, 1):
        assert m["key"] == f"{low}-{i:02d}"
        assert m["video_key"] == f"ac-{m['key']}"
        assert m["title"] and 2 <= len(m["objectives"]) <= 5 and all(o.endswith(".") for o in m["objectives"])
        assert 90 <= m["duration_s"] <= 420 and m["duration_s"] % 60 == 0
        assert m["legacy_video"] is None or isinstance(m["legacy_video"], str)
        words = len(m["transcript_md"].split())
        assert 120 <= words <= 700, f"{m['key']} transcript has {words} words"
        t = m["task"]
        assert t["kind"] in {"route", "audit", "attest"} and t["instruction"]
        assert isinstance(t.get("practice", False), bool)
        if t["kind"] == "attest":
            assert t["statement"]
        if t["kind"] == "audit":
            assert t["action"]


@pytest.mark.parametrize("code", CODES)
def test_task_paths_match_real_routes(code):
    for m in COURSES[code]["modules"]:
        t = m["task"]
        if t["kind"] != "route":
            continue
        rx = re.compile(t["match"]["path"])  # compiles
        sample = _sample(t["match"]["path"])
        assert rx.match(sample), f"{m['key']}: {sample}"
        assert any(r.match(sample) for r in ROUTES), f"{m['key']}: no route under app/(app) matches {sample}"
        assert isinstance(t["match"].get("query", {}), dict)


def test_legacy_videos_exist_and_used_once():
    known = {t["video"] for t in json.loads(TOURS.read_text(encoding="utf-8"))["tours"]}
    used = [m["legacy_video"] for c in CODES for m in COURSES[c]["modules"] if m["legacy_video"]]
    assert set(used) <= known, set(used) - known
    assert len(used) == len(set(used)), "legacy_video used twice"


@pytest.mark.parametrize("code", CODES)
def test_questions(code):
    qs = QDOCS[code]["questions"]
    mods = {m["key"] for m in COURSES[code]["modules"]}
    n, draw, _, _ = EXPECTED[code]
    keys = [q["key"] for q in qs]
    assert len(keys) == len(set(keys)), "duplicate question key"
    exam = [q for q in qs if q["pool"] == "exam"]
    check = [q for q in qs if q["pool"] == "check"]
    assert len(exam) >= 2 * draw and len(check) == 3 * n
    for k in mods:
        assert sum(q["module"] == k for q in check) == 3, k
        assert sum(q["module"] == k for q in exam) >= 2, k
    for q in qs:
        assert re.fullmatch(rf"{q['module']}-[ce]\d+", q["key"]) and q["key"].split("-")[-1][0] == q["pool"][0], q["key"]
        assert q["module"] in mods and q["pool"] in {"check", "exam"}
        assert q["kind"] in {"single", "multi", "scenario", "order"}
        ids = [o["id"] for o in q["options"]]
        assert len(ids) == len(set(ids)) and all(o["text"].strip() for o in q["options"])
        assert q["answer"] and set(q["answer"]) <= set(ids) and len(q["answer"]) == len(set(q["answer"])), q["key"]
        assert q["prompt"].strip() and q["explanation"].strip()
        if q["kind"] in ("single", "scenario"):
            assert len(ids) == 4, q["key"]
        if q["kind"] == "single":
            assert len(q["answer"]) == 1, q["key"]
        if q["kind"] == "multi":
            assert 4 <= len(ids) <= 6 and 2 <= len(q["answer"]) <= 3, q["key"]
            assert "Select all that apply" in q["prompt"], q["key"]
        if q["kind"] == "order":
            assert 3 <= len(ids) <= 6 and sorted(q["answer"]) == sorted(ids), q["key"]
        if q["kind"] == "scenario":
            assert len(q["answer"]) >= 1
        assert not any("all of the above" in o["text"].lower() or "none of the above" in o["text"].lower() for o in q["options"])
    assert sum(q["kind"] == "scenario" for q in exam) * 10 >= 3 * len(exam), "scenario share below 30 percent"
    assert any(q["kind"] == "order" for q in exam), "no order question in the exam bank"


@pytest.mark.parametrize("code", CODES)
def test_order_answer_is_the_listed_order(code):
    """Order questions list the steps in the correct order, option ids follow the alphabet."""
    for q in QDOCS[code]["questions"]:
        if q["kind"] == "order":
            assert q["answer"] == [o["id"] for o in q["options"]], q["key"]


@pytest.mark.parametrize("code", CODES)
def test_hygiene(code, sap_words):
    for key, s in _texts(code):
        low = s.lower()
        assert "·" not in s, key
        for bad in DENY:
            assert not re.search(rf"\b{re.escape(bad)}\b", low), f"{key}: deny-listed name {bad!r}"
        for w in re.findall(r"\b[A-Z][A-Z0-9_]{2,}\b", s):
            if w in GENERIC or re.fullmatch(r"(MER|VWR|STW|ENH|CAP|OWN|LEAD|ANA|PRO|BAS|AUD|ADM|MIG|OBJ)", w):
                continue
            assert w in sap_words, f"{key}: {w!r} is not in the repo's SAP sources"
    for m in COURSES[code]["modules"]:
        assert m["title"][0].isupper(), m["key"]
