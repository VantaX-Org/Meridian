"""Lane C: the risk rules (blast.evaluate) and the gate decision, without a database."""
from __future__ import annotations

from datetime import date, timedelta

from api.services import blast

TODAY = date(2026, 6, 1)
OK = {k: "ok" for k in ("ap_open_item", "ar_open_item", "po_open_item", "so_open_item", "invoice_in_process",
                         "billing_not_posted", "prod_order_open", "stock", "pr_open_item", "delivery_open")}


def kind(docs=2, cur=None, due=None):
    return {"documents": docs, "by_currency": cur, "oldest_date": None, "next_due_date": due, "flags": {}}


def run(records, views, status=OK, evidence=True):
    return blast.evaluate(records, views, status, today=TODAY, window_days=14, evidence=evidence)


V = ("vendor", "V1", ())


def test_vendor_merge_with_open_payables_needs_second_approver():
    risks, kinds, level = run({V: {"changes": [{"module": "accounts_payable"}], "role": "merged"}},
                              {V: {"ap_open_item": kind(3, {"ZAR": 70.0})}})
    assert level == "second_approver" and [r["code"] for r in risks] == ["merge_open_documents"]
    assert risks[0]["documents"] == 3 and risks[0]["by_currency"] == {"ZAR": 70.0}
    assert kinds["ap_open_item"] == {"records": 1, "documents": 3, "by_currency": {"ZAR": 70.0}}
    # the surviving record is never the risk
    assert run({V: {"changes": [{}], "role": "survivor"}}, {V: {"ap_open_item": kind()}})[2] == "info"


def test_several_kinds_are_never_added_into_one_amount():
    risks, _, _ = run({V: {"changes": [{}], "role": "merged"}},
                      {V: {"ap_open_item": kind(1, {"ZAR": 10.0}), "po_open_item": kind(1, {"ZAR": 5.0})}})
    assert risks[0]["by_currency"] is None and set(risks[0]["by_kind"]) == {"ap_open_item", "po_open_item"}


def _bank(due):
    ch = {"field": "LFBK.BANKN", "new_value": "123"}
    return run({V: {"changes": [ch], "role": None}}, {V: {"ap_open_item": kind(1, {"ZAR": 1.0}, due)}})


def test_bank_change_before_payment():
    assert _bank(TODAY + timedelta(days=14))[2] == "second_approver"   # inside the window
    assert _bank(TODAY - timedelta(days=3))[2] == "second_approver"    # already past
    assert _bank(TODAY + timedelta(days=15))[2] == "info"              # due later: documents, no risk
    assert _bank(None)[2] == "info"                                    # every item payment blocked: no unblocked due date


def test_block_flag_with_open_order_and_payment_terms_is_info_only():
    ch = {"field": "KNA1.AUFSD", "new_value": "01"}
    c = ("customer", "C1", ())
    assert run({c: {"changes": [ch], "role": None}}, {c: {"so_open_item": kind()}})[2] == "second_approver"
    assert run({c: {"changes": [{"field": "KNA1.AUFSD", "new_value": ""}], "role": None}}, {c: {"so_open_item": kind()}})[2] == "info"
    assert run({c: {"changes": [{"field": "KNB1.ZTERM", "new_value": "Z1"}], "role": None}}, {c: {"ar_open_item": kind()}})[2] == "info"
    assert run({c: {"changes": [ch], "role": None}}, {c: {}})[2] == "none"


def test_no_evidence_or_a_kind_not_read_is_unknown_and_flagged():
    ch = {"field": "LFBK.BANKN", "new_value": "1"}
    risks, _, level = run({V: {"changes": [ch], "role": None}}, {}, evidence=False)
    assert level == "unknown" and [r["code"] for r in risks] == [blast.UNCHECKED]
    assert blast.needs_second_approver({"level": level, "risks": risks}, "enforce")      # a gate that is blind is not a gate
    assert not blast.needs_second_approver({"level": level, "risks": risks}, "warn")
    # a field that is in no rule: unknown, but no second approver
    risks, _, level = run({V: {"changes": [{"field": "LFA1.NAME1", "new_value": "x"}], "role": None}}, {}, evidence=False)
    assert level == "unknown" and risks == [] and not blast.needs_second_approver({"level": level, "risks": risks}, "enforce")
    # a kind a rule needs has coverage other than ok
    risks, _, level = run({V: {"changes": [ch], "role": None}}, {V: {}}, status={**OK, "ap_open_item": "not_read"})
    assert level == "unknown" and risks[-1]["code"] == blast.UNCHECKED


def test_facts_and_gate_modes():
    a = {"level": "second_approver", "risks": [{"code": "merge_open_documents"}],
         "kinds": {"ap_open_item": {"documents": 3}, "stock": {"documents": 2}}}
    assert blast.facts(a) == {"blast_level": "second_approver", "blast_codes": ["merge_open_documents"], "open_documents": 5}
    assert blast.facts(None)["blast_level"] == "none"
    assert blast.needs_second_approver(a, "enforce") and not blast.needs_second_approver(a, "warn")
    assert not blast.needs_second_approver(a, "off") and not blast.needs_second_approver(None, "enforce")
