"""The English catalogue of the move slices' server text (frontend/lib/v2/i18n/move/en.json) and the ids the API
sends for it: en.json is what scripts/export_move_text.py writes from the live registries today, and every id a pack
list, load order or dry run sends is in it. The German and Japanese catalogues are held to en.json by
frontend/lib/v2/i18n/move/move.test.ts."""
from __future__ import annotations

import json

from api.services.migration import mapping_packs as mp
from api.services.migration import move_checks as mc
from api.services.migration import move_join as mj
from scripts import export_move_text as ex


def _catalogue() -> dict[str, str]:
    return json.loads(ex.OUT.read_text(encoding="utf-8"))


def test_en_json_is_fresh():
    assert ex.OUT.read_text(encoding="utf-8") == ex.render(), "run python scripts/export_move_text.py"


def test_every_id_the_api_sends_is_in_the_catalogue():
    cat = _catalogue()
    for pid, body in mp.shipped().items():
        tgt = mj.target_of(body)
        if body.get("title"):
            assert cat[f"pack.{pid}"] == body["title"]
        for k, o in mj.objects(tgt).items():
            assert cat[f"object.{tgt}:{k}"] == o["name"]
        for k, text in mj.gaps(body).items():
            assert cat[f"gap.{tgt}.{k}"] == text
        order = mj.object_order(body) if tgt in mj.TARGETS else None
        for o in (order or {}).get("objects", []):
            for p in o["prerequisites"]:
                assert cat[p["via_id"]] == p["via"], p
    for model in mc.models():
        for tbl in mp.canonical(model)["tables"]:
            assert cat[f"table.{model}.{tbl}"] == mc.table_text(model, tbl)
        for key in mc.model(model)["checks"]:
            base = mc.message_id(model, key)
            e = mc.entry(model, key)
            assert (cat[f"{base}.message"], cat[f"{base}.why"], cat[f"{base}.fix"], cat[f"{base}.source"]) == \
                (e["message"], e["why_it_matters"], e["fix"], e["cite"])


def test_a_pattern_check_shares_the_pattern_s_id_and_fills_its_values():
    assert mc.message_id("documents", "DOC-REF-PURCHASE-ITEM-MATERIAL") == "check.documents.DOC-REF-*"
    assert mc.message("documents", "DOC-PO-EXPIRED", {"date": "2027-01-01"}) == "Ended before the cutover date 2027-01-01"
