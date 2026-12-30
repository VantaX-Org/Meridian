"""SuccessFactors pre-flight: one ``$count`` per entity set of the tenant catalogue, before any data is read.

Each set gets a status from SF's own answer, so the extract states why a set was not read and the customer
knows which permissions to grant before the run:

- ``ok``: counted (``count``; ``None`` when SF answers ``-1`` and one ``$top=1`` read says whether it has data);
- ``not_permitted``: COE0020 or HTTP 401/403, the API user lacks the permission;
- ``feature_off``: COE0025, the feature is not enabled on this tenant;
- ``key_read_only``: tagged "Results List Not Supported" in $metadata (no request sent) or COE0018;
- ``not_in_system``: HTTP 404;
- ``source_error``: anything else (the COE code and message are kept);
- ``excluded``: excluded on this system by its overrides (api/services/source_overrides.py); no request sent.

Counts and codes only: no record value is stored. Generic for every tenant; names come from the catalogue.
"""
from __future__ import annotations

import csv
import io
import re
from collections import Counter
from concurrent.futures import ThreadPoolExecutor

from .successfactors import catalogue

STATUSES = ("ok", "not_permitted", "feature_off", "key_read_only", "not_in_system", "source_error", "excluded")
# what SF's error code says about the set, whatever the HTTP status it came with
_BY_CODE = {"COE0020": "not_permitted", "COE0025": "feature_off", "COE0018": "key_read_only"}
_COE = re.compile(r"\b(COE[_A-Z0-9]+)")  # [COE0020], COE_PROPERTY_NOT_FOUND
# the numbered code in the message is the specific one: SF's JSON "code" (COE_GENERAL_FORBIDDEN) is generic
_COE_MESSAGE = re.compile(r"\[(COE[_A-Z0-9]+)\]\s*([^\n\"]*?)\s*(?: :: |\"|$)", re.M)
UNTAGGED = "(no module tag)"


def coe_code(text: str) -> str | None:
    """The SF error code in an error message or body (``[COE0025]Unsupported feature`` → ``COE0025``)."""
    m = _COE_MESSAGE.search(text or "") or _COE.search(text or "")
    return m[1] if m else None


def sf_message(text: str) -> str:
    """SF's own words after its code ("UserAccount OData entity permission is not enabled, ..."): on a
    COE0020 it names the permission to grant. Empty when the text carries no coded message."""
    m = _COE_MESSAGE.search(text or "")
    return m[2][:200] if m else ""


def http_status(e: Exception) -> int | None:
    """The HTTP status behind a connector error: the httpx response it was raised from, else ``e.status``."""
    resp = getattr(e.__cause__, "response", None)
    code = getattr(resp, "status_code", None)
    return code if isinstance(code, int) else getattr(e, "status", None)


def classify(http: int | None, coe: str | None) -> str:
    """The pre-flight status of an SF refusal. The COE code decides first: a 400 with COE0025 is a feature the
    tenant has switched off, not a missing permission."""
    if coe in _BY_CODE:
        return _BY_CODE[coe]
    if http == 404:
        return "not_in_system"
    if http in (401, 403):
        return "not_permitted"
    return "source_error"


def refusal(e: Exception) -> tuple[str, str | None]:
    """(status, COE code) of a connector error."""
    coe = coe_code(str(e))
    return classify(http_status(e), coe), coe


def probe(connector, entity_set: str) -> dict:
    """One set's pre-flight entry: ``$count``, and a ``$top=1`` read when SF cannot count it (``-1``)."""
    try:
        n = connector.count(entity_set)
        if n < 0:
            n = None
            has_data = len(connector.read_entity_set(entity_set, top=1)) > 0
        else:
            has_data = n > 0
        return {"set": entity_set, "status": "ok", "count": n, "has_data": has_data}
    except Exception as e:  # the tenant's answer is the result
        status, coe = refusal(e)
        return {"set": entity_set, "status": status, "coe": coe, "http": http_status(e), "detail": str(e)[:200]}


def preflight(connector, edmx: str, workers: int = 4, skip=frozenset()) -> list[dict]:
    """Every catalogue set's pre-flight entry, in name order, ``workers`` requests at a time. A set tagged
    "Results List Not Supported" is not requested: it can only be read by key. Each entry carries the set's
    module tags (``tags``) for the permission checklist. A set in ``skip`` is not requested either (``excluded``)."""
    sets = catalogue(edmx)["sets"]
    listable = [n for n in sorted(sets) if sets[n]["results_list"] and n not in skip]
    with ThreadPoolExecutor(max_workers=max(1, workers)) as pool:
        done = dict(zip(listable, pool.map(lambda n: probe(connector, n), listable)))
    return [{**(done.get(n) or {"set": n, "status": "excluded" if n in skip else "key_read_only"}),
             "tags": [t for t in sets[n]["tags"] if t != "Results List Not Supported"]} for n in sorted(sets)]


def summary(results: list[dict]) -> dict:
    """Sets per status, how many were counted and how many hold data."""
    by = Counter(r["status"] for r in results)
    return {"sets": len(results), **{s: by.get(s, 0) for s in STATUSES},
            "counted": sum(1 for r in results if r.get("count") is not None),
            "with_data": sum(1 for r in results if r.get("has_data"))}


def checklist(results: list[dict]) -> list[dict]:
    """The permissions to grant the API user: every not_permitted set, grouped by the set's first $metadata
    module tag (the tenant's own area name, e.g. "EC - Position Management"). RBP permission names are not
    guessed: the area and the set names are what an administrator grants against."""
    areas: dict[str, list[str]] = {}
    for r in results:
        if r["status"] == "not_permitted":
            areas.setdefault((r.get("tags") or [UNTAGGED])[0], []).append(r["set"])
    return [{"area": a, "sets": sorted(s)} for a, s in sorted(areas.items())]


def checklist_csv(results: list[dict]) -> str:
    """One row per set to grant: area, set, SF error code, SF's message (which names the permission)."""
    buf = io.StringIO()
    w = csv.writer(buf)
    w.writerow(["area", "entity_set", "coe", "sf_message"])
    by = {r["set"]: r for r in results}
    for g in checklist(results):
        for s in g["sets"]:
            w.writerow([g["area"], s, by[s].get("coe") or "", sf_message(by[s].get("detail") or "")])
    return buf.getvalue()


def checklist_markdown(results: list[dict]) -> str:
    """The checklist as markdown for the customer's SF administrator."""
    s = summary(results)
    lines = ["# SuccessFactors API user: permissions to grant", "",
             f"{s['not_permitted']} of {s['sets']} entity sets are refused to the API user "
             "(COE0020 or HTTP 403). Grant read access to each set below, grouped by its module.", ""]
    by = {r["set"]: r for r in results}
    for g in checklist(results):
        lines += [f"## {g['area']}", ""]
        lines += [f"- [ ] {n}" + (f": {m}" if (m := sf_message(by[n].get("detail") or "")) else "") for n in g["sets"]]
        lines.append("")
    off = [r["set"] for r in results if r["status"] == "feature_off"]
    if off:
        lines += ["## Features switched off on this tenant (COE0025)", "",
                  "Not a permission: enable the feature in Provisioning only if the data is needed.", "",
                  *[f"- {n}" for n in off], ""]
    return "\n".join(lines)
