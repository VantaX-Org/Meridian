#!/usr/bin/env python3
"""Refresh sap/dictionaries/sap_release_state/release_state.json from SAP's own release files.

SAP publishes the release state of every ABAP object in the GitHub repository SAP/abap-atc-cr-cv-s4hc
(https://github.com/SAP/abap-atc-cr-cv-s4hc, Apache License 2.0, see its LICENSE and REUSE.toml):

* src/objectReleaseInfo_PCELatest.json  private cloud and on premise ("use the release version file with the string
  _PCE_ included" for on-premise, the repository's README)
* src/objectReleaseInfoLatest.json      public cloud
* src/objectClassifications_SAP.json    classic API classification (classicAPI / noAPI)

The three files are about 25 MB. Meridian ships a derived extract holding only the objects it uses: every function
module in sap/interfaces.yaml, every CDS view an HTTP entry is backed_by, and every ECC and EWM table the extraction
registry reads. The extract names the commit and the SHA-256 of each file it came from, so anyone can re-derive it.

    python3 scripts/refresh_release_state.py                 # SAP's main branch as it is now
    python3 scripts/refresh_release_state.py --commit <sha>  # a pinned commit
    python3 scripts/refresh_release_state.py --from-dir DIR  # files already downloaded (offline); give --commit too

Stdlib only for the download. Author: NXT Jidoku.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import sys
import urllib.request
from datetime import date
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

REPO = "SAP/abap-atc-cr-cv-s4hc"
FILES = {"pce": ("src/objectReleaseInfo_PCELatest.json", "objectReleaseInfo"),
         "pub": ("src/objectReleaseInfoLatest.json", "objectReleaseInfo"),
         "cls": ("src/objectClassifications_SAP.json", "objectClassifications")}
OUT = ROOT / "sap/dictionaries/sap_release_state/release_state.json"
KEEP = ("state", "successorClassification", "successorConceptName", "labels", "softwareComponent",
        "applicationComponent")


def wanted() -> set[tuple[str, str]]:
    """(objectType, objectKey) of every object Meridian uses."""
    import yaml

    from sap.extraction_registry import SYSTEM_EXTRACTIONS

    reg = yaml.safe_load((ROOT / "sap/interfaces.yaml").read_text())["interfaces"]
    out = {("FUNC", e["id"]) for e in reg if e["kind"] == "rfc" and "name_from_env" not in e}
    out |= {("CDS_STOB", v) for e in reg for v in e.get("backed_by") or []}
    # the released read path (sap/released_reads.yaml): every successor view a table mapping names
    mapping = yaml.safe_load((ROOT / "sap/released_reads.yaml").read_text()).get("tables") or {}
    out |= {("CDS_STOB", str(t["view"]).upper()) for t in mapping.values()}
    for system in ("ecc", "ewm"):
        for targets in SYSTEM_EXTRACTIONS[system].values():
            out |= {("TABL", t.source) for t in targets if t.source[:1].isupper() or t.source.startswith("/SCWM/")}
    return out


def _get(url: str) -> bytes:
    req = urllib.request.Request(url, headers={"User-Agent": "meridian-release-state-refresh"})
    with urllib.request.urlopen(req, timeout=120) as r:  # noqa: S310 - fixed https URL
        return r.read()


def head_commit() -> tuple[str, str]:
    d = json.loads(_get(f"https://api.github.com/repos/{REPO}/commits/main"))
    return d["sha"], d["commit"]["committer"]["date"]


def derive(raw: dict[str, bytes], commit: str, committed_at: str) -> dict:
    want = wanted()
    # every released-successor view SAP names for a table Meridian reads, so "has a released successor" is a fact
    # of the extract, whether or not sap/released_reads.yaml maps it yet
    pce = json.loads(raw["pce"])[FILES["pce"][1]]
    want |= {("CDS_STOB", s["objectKey"]) for o in pce if (o["objectType"], o["objectKey"]) in want
             and o["objectType"] == "TABL" for s in o.get("successors") or [] if s["objectType"] == "CDS_STOB"}
    objects: dict[str, dict] = {}
    files = {}
    for key, (path, list_key) in FILES.items():
        data = raw[key]
        entries = json.loads(data)[list_key]
        files[key] = {"path": path, "sha256": hashlib.sha256(data).hexdigest(), "objects": len(entries)}
        for o in entries:
            k = (o["objectType"], o["objectKey"])
            if k not in want:
                continue
            slim = {f: o[f] for f in KEEP if o.get(f)}
            slim["group"] = o["tadirObjName"]
            if o.get("successors"):
                slim["successors"] = [{"type": s["objectType"], "name": s["objectKey"]} for s in o["successors"]]
            objects.setdefault(f"{k[0]}:{k[1]}", {})[key] = slim
    for k in want:  # an object SAP's files do not name is recorded as such, so "not listed" is a fact, not a gap
        objects.setdefault(f"{k[0]}:{k[1]}", {})
    return {
        "source": {
            "repository": f"https://github.com/{REPO}",
            "commit": commit,
            "committed_at": committed_at,
            "licence": "Apache-2.0",
            "licence_url": f"https://github.com/{REPO}/blob/{commit}/LICENSE",
            "copyright": "2020-2023 SAP SE or an SAP affiliate company and project abap-atc-cr-cv-s4hc contributors",
            "files": files,
            "derived_by": "scripts/refresh_release_state.py",
            "derived_on": date.today().isoformat(),
            "note": "An extract of SAP's files holding only the objects Meridian uses; values are SAP's, unchanged.",
        },
        "objects": dict(sorted(objects.items())),
    }


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__.split("\n", 1)[0])
    ap.add_argument("--commit", help="commit of SAP/abap-atc-cr-cv-s4hc (default: main now)")
    ap.add_argument("--committed-at", default="", help="with --from-dir: the commit's date")
    ap.add_argument("--from-dir", type=Path, help="read the three files from this directory instead of GitHub")
    a = ap.parse_args()
    if a.from_dir:
        if not a.commit:
            ap.error("--from-dir needs --commit: the extract must name the commit its files came from")
        commit, committed_at = a.commit, a.committed_at
        raw = {k: (a.from_dir / Path(p).name).read_bytes() for k, (p, _) in FILES.items()}
    else:
        commit, committed_at = (a.commit, a.committed_at) if a.commit else head_commit()
        raw = {k: _get(f"https://raw.githubusercontent.com/{REPO}/{commit}/{p}") for k, (p, _) in FILES.items()}
        # Apache-2.0, section 4(a): the licence travels with the extract
        (OUT.parent / "LICENSE").write_bytes(_get(f"https://raw.githubusercontent.com/{REPO}/{commit}/LICENSE"))
    out = derive(raw, commit, committed_at)
    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text(json.dumps(out, indent=1, sort_keys=False) + "\n")
    print(f"{OUT.relative_to(ROOT)}: {len(out['objects'])} objects from {REPO}@{commit[:12]}")


if __name__ == "__main__":
    main()
