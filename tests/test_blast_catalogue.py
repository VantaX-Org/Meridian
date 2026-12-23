"""Lane C: the open-document catalogue (the blast_radius block of sap/lineage_model.yaml) and the risk rules name only
tables and fields the SAP dictionaries hold."""
from __future__ import annotations

import pytest
import yaml

from api.services import blast, lineage
from api.services.lineage import MODEL_PATH, LineageModelError, blast_refs, build_graph, graph
from sap.ddic import get_dictionary


def test_catalogue_fields_are_in_the_dictionary():
    for family, dic in (("ecc", "ecc6"), ("s4hana", "s4hana")):
        d = get_dictionary(dic)
        for e in blast.catalogue(family):
            for tab, f, system in blast_refs(e):
                if system in (None, family) and tab in {e["table"], *e["joins"]}:
                    assert d.resolve(f"{tab}.{f}") is not None or lineage._known_field(f"{tab}.{f}"), (family, e["id"], tab, f)
    # the risk rules: every TABLE.FIELD of every rule
    seen = {f for r in blast.RISKS for f in r.get("fields", ())}
    assert seen, "RISKS names fields"
    for tf in sorted(seen):
        assert lineage._known_field(tf) is not None, tf
    for r in blast.RISKS:
        assert r["level"] in ("info", "second_approver")
        assert all(k in {e["id"] for e in blast.catalogue("ecc")} for k in r["kinds"]), r["code"]


def test_wave3_kinds_are_all_present_and_old_entries_still_load():
    ids = {e["id"] for e in blast.catalogue("ecc")}
    assert ids >= {"ap_open_item", "ar_open_item", "po_open_item", "pr_open_item", "invoice_in_process",
                   "so_open_item", "delivery_open", "billing_not_posted", "prod_order_open", "stock", "stock_value"}
    g = graph()
    # the existing /lineage/blast-radius route reads g.blast: unchanged tables, none of the catalogue-only entries
    assert {s["table"] for s in g.blast["vendor"]} == {"EKKO", "BSIK", "RBKP", "EINA", "EORD"}
    assert not any(s.get("open_only") for specs in g.blast.values() for s in specs)
    assert all("joins" not in s or all("." not in k for k in s["join"]) for s in g.blast["customer"])
    assert {s["table"] for s in g.blast["vendor"] if s.get("blocks_prune")} == {"EINA", "EORD"}


def test_ecc_reads_vbup_and_s4_reads_vbap_for_the_item_status():
    ecc = blast.entry("ecc", "customer", "so_open_item")
    s4 = blast.entry("s4hana", "customer", "so_open_item")
    assert "VBUP" in ecc["tables"] and [c["f"] for c in ecc["open"]] == ["ABGRU", "VBUP.GBSTA"]
    assert "VBUP" not in s4["tables"] and [c["f"] for c in s4["open"]] == ["ABGRU", "GBSTA"]


def test_an_unknown_field_in_the_catalogue_fails_the_load():
    model = yaml.safe_load(MODEL_PATH.read_text())
    next(s for s in model["blast_radius"]["vendor"] if s.get("id") == "ap_open_item")["blocked"] = "NOPE"
    with pytest.raises(LineageModelError, match="NOPE"):
        build_graph(model)
    model = yaml.safe_load(MODEL_PATH.read_text())
    next(s for s in model["blast_radius"]["customer"] if s.get("id") == "so_open_item")["open"][2]["f"] = "NOPE"
    with pytest.raises(LineageModelError, match="NOPE"):
        build_graph(model)
