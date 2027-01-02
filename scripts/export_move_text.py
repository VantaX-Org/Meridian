"""Write the English catalogue of the text the SAP move slices send the interface.

Pack titles, Migration Cockpit object names, the slices' written gaps, the load order's "via" reasons and each
consistency check's message, why it matters, fix and source reach the Cockpit load screen as English from the
server. The interface shows them in German and Japanese by a stable id instead of by their English text:

    pack.<pack id>                            a shipped pack's title
    object.<target map>:<object key>          a Migration Cockpit object's name (the ``ref`` the API sends)
    gap.<target map>.<gap key>                a written gap of the slice
    via.<target map>.<after>.<before>         a load order edge's reason (the ``via_id`` the API sends)
    check.<model>.<registry key>.<part>       part = message | why | fix | source (the ``message_id`` the API sends)
    table.<model>.<canonical table>           a canonical table's description (the finding's ``table_text``)

This script writes frontend/lib/v2/i18n/move/en.json from the live registries; de.json and ja.json translate every
id of it (frontend/lib/v2/i18n/move/move.test.ts). tests/test_move_text_catalogue.py fails when en.json is stale.
The interface shows a translation only while its English still equals the server's text, so a changed English text
reads in English until it is translated again; it never shows a stale translation.

    python scripts/export_move_text.py            write en.json
    python scripts/export_move_text.py --check    exit 1 when en.json differs
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
OUT = ROOT / "frontend" / "lib" / "v2" / "i18n" / "move" / "en.json"


def texts() -> dict[str, str]:
    from api.services.migration import mapping_packs as mp
    from api.services.migration import move_checks as mc
    from api.services.migration import move_join as mj

    out: dict[str, str] = {}

    def put(key: str, text: str) -> None:
        text = str(text or "").strip()
        if not text:
            return
        if out.get(key, text) != text:
            raise ValueError(f"{key} has two English texts: {out[key]!r} and {text!r}")
        out[key] = text

    shipped = mp.shipped()
    for pid, body in sorted(shipped.items()):
        put(f"pack.{pid}", body.get("title") or "")
    for tgt, objs in sorted(mj.OBJECTS.items()):
        for k, o in sorted(objs.items()):
            put(f"object.{tgt}:{k}", o["name"])
    for pid, body in sorted(shipped.items()):
        tgt = mj.target_of(body)
        for k, text in sorted(mj.gaps(body).items()):
            put(f"gap.{tgt}.{k}", text)
        order = mj._entity_order(body) if tgt in mj.TARGETS else None
        for e in (order or {}).get("edges", []):
            # the same (after, before) twice: object_order keeps the first edge's reason, so does the catalogue
            if e.get("required", True) and e.get("via") and mj.via_id(body, e) not in out:
                put(mj.via_id(body, e), e["via"])
    for model in mc.models():
        for tbl in sorted(mp.canonical(model).get("tables") or {}):
            put(f"table.{model}.{tbl}", mc.table_text(model, tbl))
        for key in sorted(mc.model(model)["checks"]):
            e = mc.entry(model, key)
            base = mc.message_id(model, key)
            put(f"{base}.message", e.get("message") or "")
            put(f"{base}.why", e.get("why_it_matters") or "")
            put(f"{base}.fix", e.get("fix") or "")
            put(f"{base}.source", e["cite"])
    return dict(sorted(out.items()))


def render() -> str:
    return json.dumps(texts(), ensure_ascii=False, indent=1) + "\n"


def main(argv: list[str]) -> int:
    now = render()
    if "--check" in argv:
        same = OUT.exists() and OUT.read_text(encoding="utf-8") == now
        if not same:
            print(f"{OUT.relative_to(ROOT)} is stale: run python scripts/export_move_text.py", file=sys.stderr)
        return 0 if same else 1
    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text(now, encoding="utf-8")
    print(f"{OUT.relative_to(ROOT)}: {len(json.loads(now))} texts")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
