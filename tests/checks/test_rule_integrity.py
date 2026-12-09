"""Every shipped rule must be evaluable against the SAP standard dictionary.

These guards exist because earlier rule packs contained corrupted field names
(ANLA.AIESSION …), fields on the wrong table (LFA1.BANKN), inverted
cross-field conditions and single-field 'uniqueness' checks that flagged every
multi-role user. Nothing here needs a SAP system.
"""

import glob
import sys
from pathlib import Path

import pandas as pd
import pytest
import yaml

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "scripts"))

from checks.frames import TableFrames, tables_of  # noqa: E402
from checks.runner import REGISTRY, rule_columns  # noqa: E402
from sap.ddic import get_dictionary  # noqa: E402
from sap.extraction_plan import ABAP_SYSTEM_TYPES, MODULES_BY_SYSTEM  # noqa: E402
from validate_rules import unresolved, unresolved_sf  # noqa: E402


def _rules():
    for path in sorted(glob.glob(str(ROOT / "checks/rules/**/*.yaml"), recursive=True)):
        if path.endswith("column_map.yaml"):
            continue
        doc = yaml.safe_load(Path(path).read_text()) or {}
        for rule in doc.get("rules", []):
            yield Path(path).name, doc.get("module"), rule


ALL = list(_rules())


def test_every_rule_field_exists_in_sap_dictionary():
    assert unresolved() == []


def test_every_enabled_successfactors_rule_field_exists_in_sf_dictionary():
    """SF-target rules must resolve against the SF canonical tables, not the merged ECC superset
    (which holds PA0000/PA0001/PA0008 and so hid ECC HCM rules that can never run on SF data)."""
    assert unresolved_sf() == []


def test_disabled_rules_say_why():
    sf = [r for f, m, r in ALL if m in ("employee_central", "payroll_integration")
          and r.get("enabled", True) is False and (r["id"][:3] in ("HCM", "HPY") or f.endswith("integration.generated.yaml"))]
    assert sf and all(r.get("disabled_reason") for r in sf)


def test_rule_ids_unique_and_check_classes_known():
    ids = [r["id"] for _, _, r in ALL]
    assert len(ids) == len(set(ids))
    assert {r["check_class"] for _, _, r in ALL} <= set(REGISTRY)


def test_uniqueness_is_never_a_duplicated_expression():
    offenders = [r["id"] for _, _, r in ALL if "duplicated" in str(r.get("condition", "")) + str(r.get("fail_when", ""))]
    assert offenders == []


@pytest.mark.parametrize("fname,module,rule", [a for a in ALL if a[2]["check_class"] == "cross_field_check"],
                         ids=lambda v: v["id"] if isinstance(v, dict) else None)
def test_cross_field_expression_evaluates(fname, module, rule):
    """Expression parses and runs on an empty typed frame of its own columns."""
    cols = rule_columns(rule)
    df = pd.DataFrame({c: pd.Series(["X", ""], dtype="string") for c in cols})
    res = REGISTRY["cross_field_check"](rule).run(df)
    assert res is not None and res.error is None, res.error if res else "skipped"


def test_every_rule_resolves_a_grain():
    """Each rule's tables are joinable without fan-out (joins.yaml covers them)."""
    from checks.frames import _graph
    d = get_dictionary("s4hana")
    edges, _ = _graph()
    joinable = {t for e in edges for t in (e.parent, e.child)}
    problems = []

    def frame(t, cols=()):
        keys = [f"{t}.{k}" for k in d.keys(t)]
        return pd.DataFrame(columns=list(dict.fromkeys(keys + [c for c in cols if c.startswith(t + ".")])))

    keys_only = {t: frame(t) for t in joinable}  # shared: a rule rebuilds only the tables it reads
    for fname, module, rule in ALL:
        cols = rule_columns(rule)
        tf = TableFrames(keys_only | {t: frame(t, cols) for t in tables_of(cols)}, module=module)
        try:
            built = tf.frame_for(cols, grain=rule.get("grain"))
        except ValueError as e:
            problems.append(f"{rule['id']}: {e}")
            continue
        if built is None:
            problems.append(f"{rule['id']}: no frame")
    assert problems == []


def test_value_lists_respect_ddic_fixed_values():
    """A rule may restrict a domain, never allow values SAP's domain forbids."""
    d = get_dictionary("s4hana")
    bad = []
    for _, _, r in ALL:
        vals = r.get("allowed_values") if r["check_class"] == "domain_value_check" else None
        f = d.resolve(r.get("field", "")) if r.get("field") else None
        fixed = f.allowed_values() if f else None
        if isinstance(vals, list) and fixed:
            extra = {str(v).strip() for v in vals} - fixed - {""}
            if extra:
                bad.append(f"{r['id']} {r['field']}: {sorted(extra)} not in domain {f.domain}")
    assert bad == []


# Personal / identifying data a fix instruction must never echo: refer to the field by name.
_SENSITIVE = {"NAME1", "NAME2", "NAME3", "NAME4", "NAME_FIRST", "NAME_LAST", "NAME_ORG1", "NAME_ORG2", "STRAS",
              "ORT01", "ORT02", "PSTLZ", "PFACH", "BANKN", "BANKL", "IBAN", "STCD1", "STCD2", "STCD3", "STCD4",
              "STCEG", "SMTP_ADDR", "TELF1", "TELF2", "TELFX", "ADRNR", "BIRTHDT", "DEATHDT", "FOUND_DAT",
              "LIQUID_DAT", "STREET", "CITY1", "TEL_NUMBER", "SORT1", "SORT2", "NACHN", "VORNA", "GBDAT", "BKONT",
              "KOINH", "BKREF", "MCOD1", "MCOD2", "MCOD3"}
_PUBLIC_TABLES = {"BNKA", "T012", "T012K"}  # bank directory / house banks: reference data, not personal


def test_fix_templates_never_echo_sensitive_values():
    import re
    offenders = []
    for _, _, r in ALL:
        texts = [r.get("record_fix_template") or "", r.get("fix_template") or "", *map(str, (r.get("fix_map") or {}).values())]
        fld = r.get("field") or "X.X"
        sensitive_rule = fld.split(".")[-1] in _SENSITIVE and fld.split(".")[0] not in _PUBLIC_TABLES
        for ph in re.findall(r"\{([^}]+)\}", " ".join(texts)):
            t, _, f = ph.partition(".")
            if (f in _SENSITIVE and t not in _PUBLIC_TABLES) or (ph in ("actual_value", "invalid_value") and sensitive_rule):
                offenders.append((r["id"], ph))
    assert offenders == []


def test_ecc_dictionary_misses_are_only_s4_moved_fields():
    """Fields absent from the ECC DDIC (S/4 status fields) are repointed to their ECC table
    (VBUK/VBUP) by TableFrames; anything else missing on ECC is a real defect."""
    from checks.frames import _MOVED
    from validate_rules import rule_refs
    ecc = get_dictionary("ecc6")
    s4 = get_dictionary("s4hana")
    missing = set()
    for _, _, r in ALL:
        for ref in rule_refs(r):
            t, f = ref.split(".")
            if t[0] in "ZY" or f.startswith(("ZZ", "YY")) or ecc.resolve(ref):
                continue
            if ecc.table(t) is None and s4.resolve(ref):
                continue  # S/4-only table (MATDOC): resolves on S/4, has no ECC counterpart
            if ref not in _MOVED or ecc.resolve(_MOVED[ref]) is None:
                missing.add(ref)
    assert missing == set()


# A rule that reads a field its module's extraction plan never requests is silently skipped at
# run time ("tables/fields not in extract"), which is invisible in the score: the rule simply
# contributes nothing. Nothing else asserts that the plan and the active rule set agree, so this
# compares them directly. One case per ABAP system: plan_modules() plans ABAP tables, while
# SuccessFactors, Ariba and Concur entities are planned by their connectors from the
# OData/REST entity definitions, so it is not their authority.
def _active_columns(modules) -> set[str]:
    """Columns the modules' active rules read, on ABAP tables only.

    A module can mix both: fleet_management reads FLEET/EQUI/ILOA *and* the canonical
    FLEET_MASTER entity, which its connector plans from the entity definition. Only the
    ABAP half is plan_modules()' responsibility.
    """
    from checks.runner import module_rules, rule_columns, target_columns
    d = get_dictionary("s4hana")
    out: set[str] = set()
    for module in modules:
        for r in module_rules(module):
            if r.get("enabled") is False:  # not run, so its fields need not be extracted
                continue
            for c in set(rule_columns(r)) | set(target_columns(r)):
                t = d.table(c.split(".", 1)[0])
                if t is not None and str(t.provenance).startswith("canonical:"):
                    continue
                out.add(c)
    return out


@pytest.mark.parametrize("system_type", sorted(ABAP_SYSTEM_TYPES))
def test_extraction_plan_covers_every_field_the_active_rules_read(system_type):
    from sap.extraction_plan import plan_modules

    modules = MODULES_BY_SYSTEM.get(system_type, [])
    plan = plan_modules(modules, get_dictionary("s4hana"), system_type=system_type)
    covered = {f"{t}.{f}" for t, p in plan.items() for f in p.fields}
    missing = sorted(_active_columns(modules) - covered)
    assert not missing, (
        f"{system_type}: the extraction plan never requests {len(missing)} field(s) its active "
        f"rules read, so those rules would skip at run time: {missing[:8]}"
    )


# ``sap/data_dictionary.py`` is the curated metadata the rule reconciler
# (checks/rule_reconciler.py) reconciles domain values and mandatory-field coverage
# against. It is a second, hand-maintained description of the same SAP fields as the
# shipped DDIC bundle (``sap/dictionaries/``), and it had silently rotted: it named 23
# fields no SAP table has (``BUT000.BU_TYPE`` where SAP says ``BUT000.TYPE``,
# ``LFA1.BANKN`` which lives on LFBK, ``EQUI.EQKTX`` which lives on EQKT) and two tables
# the bundle does not contain (GRACRISK, MCH7). Because the reconciler treats every
# curated entry as something that must be judged, those phantom entries produced
# mandatory-field "coverage gaps" that could never be closed without inventing rules for
# fields that do not exist. A curated reference that does not resolve is a defect in the
# catalogue, so pin it here.
def test_curated_dictionary_references_only_real_dictionary_fields():
    from sap.data_dictionary import DATA_DICTIONARY

    d = get_dictionary("s4hana")
    bad_tables: list[str] = []
    bad_fields: list[str] = []
    for table, fields in DATA_DICTIONARY.items():
        resolved = d.table(table)
        if resolved is None:
            bad_tables.append(table)
            continue
        for field in fields:
            if field not in resolved.fields:
                bad_fields.append(f"{table}.{field}")
    assert not bad_tables, (
        f"sap/data_dictionary.py declares {len(bad_tables)} table(s) the shipped DDIC bundle "
        f"does not contain, so the reconciler can never judge them: {sorted(bad_tables)}"
    )
    assert not bad_fields, (
        f"sap/data_dictionary.py declares {len(bad_fields)} field(s) their SAP table does not "
        f"have, so the reconciler reports unfixable coverage gaps for them: {sorted(bad_fields)}"
    )
