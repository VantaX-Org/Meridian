"""Enrichment: validators, offline provider, tenant gating, online stubs, fix provenance.
All identifiers are published examples or synthetic; the online tests use a fake transport, never the network."""
import pytest

from checks.enrichment import enabled_providers, suggestions_for_rule
from checks.enrichment.offline import OfflineProvider
from checks.enrichment.online import GleifProvider, RateLimited, ViesProvider
from checks.fix_generator import FixGenerator
from checks.types.format_check import VALIDATORS, FormatCheck


@pytest.mark.parametrize("fmt, good, bad", [
    ("uk_vat", "GB123456782", "GB123456783"), ("uk_vat", "GB 123 4567 82", "123"),
    ("in_gstin", "27AAPFU0939F1ZV", "27AAPFU0939F1ZX"),
    ("au_abn", "51 824 753 556", "51 824 753 557"),
    ("br_cnpj", "11.222.333/0001-81", "11.222.333/0001-82"), ("br_cnpj", "11.222.333/0001-81", "11111111111111"),
    ("us_ein", "12-3456789", "07-1234567"),
    ("za_vat", "4123456789", "5123456789"),
    ("bic", "DEUTDEFF", "DEUTXXFF"), ("bic", "DEUTDEFF500", "DEUT"),
    ("lei", "529900T8BM49AURSDO55", "529900T8BM49AURSDO56"),
    ("e164", "+27821234567", "0821234567"),
    ("iso_country", "ZA", "UK"), ("iso_currency", "ZAR", "ZZZ"), ("iso_uom", "KGM", "kg!"),
])
def test_validator(fmt, good, bad):
    assert VALIDATORS[fmt](good) and not VALIDATORS[fmt](bad)


def test_format_check_runs_new_formats_and_skips_blank():
    import pandas as pd
    res = FormatCheck({"id": "X", "field": "C", "format": "iso_currency"}).run(pd.DataFrame({"C": ["ZAR", "ZZZ", None]}))
    assert (res.affected_count, res.total_count) == (1, 2)


def test_rule_pack_loads_and_tax_rules_ship_disabled():
    import yaml
    rows = yaml.safe_load(open("checks/rules/ecc/banking_tax.yaml"))["rules"]
    new = [r for r in rows if r["id"] >= "BKT288"]
    assert len(new) == 16 and all(r["format"] in VALIDATORS for r in new)
    assert {r["id"] for r in new if r.get("enabled") is False} >= {"BKT293", "BKT294"}
    assert not [r for r in new if r["format"] == "uk_vat" and r.get("enabled") is False]


@pytest.mark.parametrize("kind, value, ctx, proposed, status", [
    ("country", "south africa", {}, "ZA", "normalised"), ("country", "ZA", {}, "ZA", "valid"),
    ("country", "Narnia", {}, None, "invalid"),
    ("currency", "zar", {}, "ZAR", "normalised"), ("uom", "PC", {}, "PCE", "normalised"),
    ("phone", "082 123 4567", {"land1": "ZA"}, "+27821234567", "normalised"),
    ("iban", "gb82 west 1234 5698 7654 32", {}, "GB82WEST12345698765432", "normalised"),
    ("bic", "deutdeff", {}, "DEUTDEFF", "normalised"),
    ("tax_id", "123456782", {"land1": "GB"}, None, None),
    ("address", "12  main STREET", {"land1": "GB"}, "12 Main Street", "normalised"),
])
def test_offline_provider(kind, value, ctx, proposed, status):
    s = OfflineProvider().enrich(kind, value, ctx)
    assert s is not None and s.source == "offline"
    if status:
        assert (s.proposed, s.status) == (proposed, status)


def test_default_is_offline_only_and_flag_must_be_exactly_true():
    assert [p.name for p in enabled_providers(None)] == ["offline"]
    assert [p.name for p in enabled_providers({"online": {"gleif": "yes", "vies": 1}})] == ["offline"]
    assert [p.name for p in enabled_providers({"online": {"gleif": True}}, transport=lambda u: {})] == ["offline", "gleif"]


GLEIF = {"data": {"attributes": {"entity": {"legalName": {"name": "ACME LTD"}}, "registration": {"status": "ISSUED"}}}}


def test_gleif_caches_and_rate_limits_and_skips_bad_lei():
    calls, now = [], [0.0]
    g = GleifProvider(transport=lambda u: calls.append(u) or GLEIF, per_minute=2, clock=lambda: now[0])
    s = g.enrich("lei", "529900T8BM49AURSDO55", {"field": "LFA1.X"})
    assert s.proposed == "ACME LTD" and s.source == "online" and s.provider == "gleif"
    g.enrich("lei", "529900T8BM49AURSDO55", {})            # cache hit
    assert len(calls) == 1
    assert g.enrich("lei", "529900T8BM49AURSDO56", {}) is None and len(calls) == 1  # bad checksum: no request
    g._ttl = 0
    g.enrich("lei", "529900T8BM49AURSDO55", {})
    with pytest.raises(RateLimited):
        g.enrich("lei", "529900T8BM49AURSDO55", {})
    now[0] = 61
    g.enrich("lei", "529900T8BM49AURSDO55", {})            # window passed


def test_vies_stub_with_fake_transport():
    v = ViesProvider(transport=lambda u: {"isValid": True, "name": "ACME GMBH"} if "/DE/" in u else {"isValid": False})
    assert v.enrich("tax_id", "DE123456788", {}).proposed == "ACME GMBH"
    assert v.enrich("tax_id", "FR123", {}).status == "invalid"
    assert v.enrich("country", "ZA", {}) is None


def test_suggestions_flow_into_fix_with_provenance_and_no_sql():
    rule = {"field": "TCURC.ISOCD", "format": "iso_currency"}
    recs = [{"record_key": "WAERS=ZAR", "ISOCD": "zar", "WAERS": "ZAR"}, {"record_key": "WAERS=XXX", "ISOCD": "???", "WAERS": "XXX"}]
    sug = suggestions_for_rule(rule, recs, enabled_providers(None))
    assert list(sug) == ["WAERS=ZAR"]
    fixes = FixGenerator().build_record_fixes(recs, "WAERS", "ISOCD", {"__other__": "fix"}, None, "TCURC", enrichment=sug)
    a, b = fixes
    assert (a.proposed_value, a.auto_fix, a.sql_statement) == ("ZAR", False, None)
    assert a.provenance["provider"] == "offline" and a.provenance["source"] == "offline" and "steward approval" in a.fix_instruction
    assert b.provenance is None and b.proposed_value is None
