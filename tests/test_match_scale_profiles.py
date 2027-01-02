"""Vendor/receivable profiles, big-block matching, honest truncation, households, multi-country standardisation.
All synthetic; no database."""

import json
import random
import string
import time
from pathlib import Path
from unittest.mock import MagicMock

import pandas as pd

import workers.tasks.run_match as rm
from api.services.customer_groups import hierarchy_groups, households
from api.services.merge_explain import norm_legal_name
from sap.deterministic.intl import phone_e164, postcode
from workers.tasks.run_match import PROFILES, candidate_pairs, match_frame, pass_columns, profile_candidates

_ROOT = Path(__file__).resolve().parent.parent


def _word(rng: random.Random, n: int = 6) -> str:
    return "".join(rng.choice(string.ascii_uppercase) for _ in range(n))


def test_phone_and_postcode_agree_across_formats_and_countries() -> None:
    za = {phone_e164(v, "ZA") for v in ("(011) 555 0100", "+27 (0)11 555 0100", "0027115550100", "+27 011 555 0100")}
    assert za == {"+27115550100"}
    assert phone_e164("(020) 7946 0958", "GB") == phone_e164("+44 (0)20 7946 0958") == "+442079460958"
    assert phone_e164("(212) 555-0147 x12", "US") == phone_e164("+1 212 555 0147") == "+12125550147"
    assert phone_e164("030 123456", "DE") == "+4930123456"
    assert phone_e164("0412 345 678", "AU") == "+61412345678"
    assert phone_e164("555 0100", None) == "" and phone_e164("12", "ZA") == ""  # not canonical: never a key
    assert postcode("sw1a 1aa", "GB") == "SW1A1AA" and postcode("1234 ab", "NL") == "1234AB"
    assert postcode("10001-1234", "US") == "10001" and postcode("501", "DE") == "00501"
    assert postcode("0157", "ZA") == postcode("157", "ZA") == "0157"


def test_legal_suffixes_of_many_countries_reduce_to_the_bare_name() -> None:
    for raw in ("Acme CC", "Acme (Pty) Ltd CC", "Acme GmbH", "Acme S.A.", "Acme Corporation", "Acme LLC",
                "Acme Pty Ltd", "Acme B.V.", "Acme Sp. z o.o.", "Acme s.r.o.", "Acme ApS", "Acme Inc."):
        assert norm_legal_name(raw) == "acme", raw


def test_vendor_and_receivable_profile_fields_exist_in_the_sap_dictionary() -> None:
    tables = _ROOT / "sap/dictionaries/ecc6/tables"
    fields = {}
    for t in ("LFA1", "LFBK", "ADR6", "KNA1", "KNBK"):
        fields[t] = {f["name"] for f in json.loads((tables / f"{t}.json").read_text())["fields"]}
    for module in ("accounts_payable", "accounts_receivable"):
        cols = {c for p in PROFILES[module]["passes"] for c in pass_columns(p)}
        cols |= {r[0] for r in PROFILES[module]["rules"]} | {PROFILES[module]["id"]}
        derived = {o for o, *_ in PROFILES[module]["standardise"]}
        for c in cols - derived:
            table, field = c.split(".")
            assert field in fields[table], c


def test_vendor_profile_pairs_on_tax_bank_phone_and_name_in_other_formats() -> None:
    df = pd.DataFrame({
        "LFA1.LIFNR": ["V1", "V2", "V3", "V4", "V5"],
        "LFA1.NAME1": ["Steel Works (Pty) Ltd", "Different Name", "STEEL WORKS PTY LTD", "Hamburg Stahl GmbH", "Other"],
        "LFA1.LAND1": ["ZA", "ZA", "ZA", "DE", "DE"],
        "LFA1.PSTLZ": ["157", "2000", "0157", "20095", "20095"],
        "LFA1.TELF1": ["(011) 555 0100", "+27 11 555 0100", "0000", "040 123456", "+49 40 123456"],
        "LFA1.STCEG": [None, "ZA1", None, "DE9", "DE9"],
        "LFBK.BANKL": ["250655", "250655", None, None, None],
        "LFBK.BANKN": ["1234567890", "1234567890", None, None, None],
    })
    found, rep = profile_candidates(df, "accounts_payable")
    assert (0, 1) in found and {"bank_account", "phone"} <= set(found[(0, 1)])  # +27 vs national phone
    assert (0, 2) in found and "name_in_postcode" in found[(0, 2)]  # "157" and "0157" are one ZA postcode
    assert (3, 4) in found and {"vat_registration", "phone"} <= set(found[(3, 4)])
    assert rep["tax_number_1"]["status"] == "complete" or rep["tax_number_1"]["status"] == "skipped"


def test_big_block_is_compared_not_skipped_with_measured_recall(capsys) -> None:
    rng = random.Random(11)
    n = 20_000  # one postcode: 66x the old MAX_BLOCK, would have been skipped whole
    rows = [{"BUT000.PARTNER": str(i), "BUT000.NAME_ORG1": f"{_word(rng)} {_word(rng)} {_word(rng, 4)}",
             "ADRC.COUNTRY": "DE", "ADRC.POST_CODE1": "10115"} for i in range(n)]
    planted, first_char = set(), set()
    for k, base in enumerate(rng.sample(rows, 200)):
        name = list(base["BUT000.NAME_ORG1"])
        pos = rng.choice([i for i, ch in enumerate(name) if ch != " "])  # a typo anywhere in the name
        name[pos] = rng.choice(string.ascii_uppercase.replace(name[pos], ""))
        pid = str(n + k)
        rows.append({**base, "BUT000.PARTNER": pid, "BUT000.NAME_ORG1": "".join(name)})
        planted.add((base["BUT000.PARTNER"], pid))
        if pos == 0 or name[pos - 1] == " ":
            first_char.add(tuple(sorted((base["BUT000.PARTNER"], pid))))
    df = pd.DataFrame(rows)
    t = time.monotonic()
    pairs, stats = candidate_pairs(df, "business_partner")
    secs = time.monotonic() - t
    found = {tuple(sorted((df.at[a, "BUT000.PARTNER"], df.at[b, "BUT000.PARTNER"]))) for a, b, _ in pairs}
    want = {tuple(sorted(p)) for p in planted}
    recall, precision = len(found & want) / len(want), len(found & want) / max(len(found), 1)
    inner = want - first_char
    inner_recall = len(found & inner) / len(inner)
    print(f"RECALL {recall:.3f} (typo not in a word's first letter {inner_recall:.3f}) "
          f"PRECISION {precision:.3f} rows={len(df)} secs={secs:.1f}")
    assert stats["blocks_windowed"] == 1 and stats["records_not_compared"] == 0
    # ceiling, not a window problem: near_pairs compares token-sorted names, so a typo in a word's first
    # letter moves that word and the pair falls under the 0.8 threshold even in a small block
    assert inner_recall >= 0.99 and recall >= 0.85 and precision >= 0.95
    assert secs < 120


class _Session(MagicMock):
    pass


def _frame(n: int) -> pd.DataFrame:
    return pd.DataFrame({"KNA1.KUNNR": [f"C{i}" for i in range(n)], "KNA1.NAME1": ["Same Name"] * n,
                         "KNA1.LAND1": ["ZA"] * n, "KNA1.STCEG": [f"ZA{i // 2}0000" for i in range(n)]})


def test_match_frame_reports_candidates_not_scored_and_why(monkeypatch) -> None:
    import api.services.match_engine as me

    monkeypatch.setattr(me, "score_candidate_pair", lambda *a, **k: {"auto_action": "queued"})
    monkeypatch.setattr(rm, "MAX_CANDIDATES", 5)
    out = match_frame(_frame(12), "sd_customer_master", "t", _Session())
    assert out["candidates"] > 5 and out["scored"] == 5
    assert out["candidates_not_scored"] == out["candidates"] - 5 and out["not_scored_reason"] == "candidate_cap"
    monkeypatch.setattr(rm, "MAX_CANDIDATES", 10_000)
    monkeypatch.setattr(rm, "SCORE_BUDGET_S", -1)
    out = match_frame(_frame(12), "sd_customer_master", "t", _Session())
    assert out["scored"] == 0 and out["not_scored_reason"] == "time_budget"
    assert out["candidates_not_scored"] == out["candidates"]
    monkeypatch.setattr(rm, "SCORE_BUDGET_S", 100)
    out = match_frame(_frame(12), "sd_customer_master", "t", _Session())
    assert out["not_scored_reason"] is None and out["candidates_not_scored"] == 0
    assert out["scored"] == out["candidates"]


def test_candidates_are_scored_strongest_first(monkeypatch) -> None:
    import api.services.match_engine as me

    seen = []
    monkeypatch.setattr(me, "score_candidate_pair", lambda t, m, ra, rb, ida, idb, *a, **k: (
        seen.append((ida, idb)) or {"auto_action": "queued"}))
    df = pd.DataFrame({"KNA1.KUNNR": ["A", "B", "C", "D"], "KNA1.NAME1": ["Northwind Haulage", "NORTHWIND HAULAGE", "Zed", "Yet"],
                       "KNA1.LAND1": ["ZA"] * 4, "KNA1.STCEG": [None, None, "ZA555", "ZA555"]})
    match_frame(df, "sd_customer_master", "t", _Session())
    assert seen[0] == ("A", "B")  # name key + neighbours + phonetic beat one shared VAT number


def test_households_same_address_and_surname_but_not_the_same_person() -> None:
    df = pd.DataFrame({
        "KNA1.KUNNR": ["1", "2", "3", "4", "5", "6"],
        "KNA1.NAME1": ["John Smith", "Mary Smith", "J. Smith", "Peter Jones", "Ann Smith", "Acme Traders"],
        "KNA1.STRAS": ["12 Oak Street", "12 Oak St", "12 oak street", "12 Oak Street", "PO Box 55", "12 Oak Street"],
        "KNA1.PSTLZ": ["2196", "2196", "2196", "2196", "2196", "2196"],
        "KNA1.LAND1": ["ZA"] * 6,
    })
    out = households(df)
    assert [sorted(h["members"]) for h in out["households"]] == [["1", "2", "3"]]
    assert all(h["surname"] == "smith" for h in out["households"])
    assert "4" not in {m for h in out["households"] for m in h["members"]}  # other surname
    assert "5" not in {m for h in out["households"] for m in h["members"]}  # PO box is no address


def test_hierarchy_groups_follow_knvh_and_partner_functions_and_flag_cycles() -> None:
    knvh = pd.DataFrame({"KNVH.KUNNR": ["B", "C", "X"], "KNVH.HKUNNR": ["A", "B", "Y"]})
    knvp = pd.DataFrame({"KNVP.KUNNR": ["D", "D", "E"], "KNVP.PARVW": ["RG", "WE", "RG"],
                         "KNVP.KUNN2": ["A", "Z", "E"]})  # WE (ship-to) is not a parent; E>E is not an edge
    out = hierarchy_groups(knvh, knvp)
    g = {x["root"]: x for x in out["groups"]}
    assert g["A"]["members"] == ["A", "B", "C", "D"] and g["A"]["depth"] == 2 and not g["A"]["cycle"]
    assert g["Y"]["members"] == ["X", "Y"]
    cyc = hierarchy_groups(pd.DataFrame({"KUNNR": ["P", "Q"], "HKUNNR": ["Q", "P"]}))
    assert cyc["cycles"] == 1
