"""Description templates: parse, render and learn pairs (pure; synthetic words)."""
import random

from api.services.standardisers import (
    BUILT_IN_TERMS, Terms, apply_terms, material_description, parse_description, render_description, token_diff, tokenise,
)

TERMS = Terms(
    preferred={"s/steel": "stainless steel", "stainless": "stainless steel", "hex head": "hex"},
    abbreviations={"stainless steel": "SS", "galvanised": "GALV", "zinc plated": "ZP"},
    nouns=frozenset({"bolt", "nut", "washer"}), stopwords=frozenset({"the", "of"}))
TPL = {"parts": [{"part": "noun", "source": "token", "required": True}, {"part": "modifier", "source": "token"},
                 {"part": "attribute", "source": "token"}], "case": "upper", "separator": " ", "abbreviate": True,
       "max_len": 40}


def run(desc, tpl=TPL, terms=TERMS, attrs=None, max_len=40):
    return render_description(tpl, attrs or {}, parse_description(desc, tpl, terms, None), terms, max_len)


def test_render_orders_parts_and_applies_case():
    r = run("m10 bolt zinc plated")
    assert r.text == "BOLT ZINC PLATED M10" and r.status == "reordered"


def test_variants_become_governed_phrases():
    assert run("bolt stainless steel m10").text == "BOLT STAINLESS STEEL M10"
    assert run("bolt s/steel m10").text == "BOLT STAINLESS STEEL M10"
    assert apply_terms(tokenise("S/STEEL BOLT"), TERMS) == ["stainless steel", "BOLT"]


def test_never_exceeds_max_len_and_never_cuts_a_token():
    rnd = random.Random(7)
    words = ["bolt", "nut", "s/steel", "galvanised", "zinc", "plated", "m10", "m12x40", "long", "heavy", "duty", "the"]
    allowed = {w.upper() for w in words} | {"STAINLESS", "STEEL", "SS", "GALV", "ZINC", "PLATED", "ZP"}
    for _ in range(1000):
        desc = " ".join(rnd.choice(words) for _ in range(rnd.randint(1, 9)))
        ml = rnd.choice([12, 20, 40])
        r = run(desc, max_len=ml)
        if r.text is not None:
            assert len(r.text) <= ml
            assert set(r.text.split(" ")) <= allowed, (desc, r.text)
        else:
            assert r.status in ("too_long", "no_noun")


def test_abbreviates_before_dropping_and_drops_optional_parts_last_first():
    r = run("bolt stainless steel galvanised m10", max_len=24)
    assert r.status == "shortened" and r.text == "BOLT SS GALV M10" and r.dropped == []
    r = run("bolt stainless steel galvanised m10", max_len=12)     # abbreviated is still too long: attribute goes first
    assert r.text == "BOLT SS GALV" and r.dropped == ["M10"]
    r = run("bolt stainless steel galvanised m10", max_len=7)
    assert r.text == "BOLT" and r.dropped == ["M10", "SS", "GALV"]


def test_required_parts_too_long_gives_no_text():
    r = run("bolt m10", max_len=3)
    assert r.status == "too_long" and r.text is None


def test_no_noun():
    assert run("m10 123").status == "no_noun"


def test_conforming_description_is_returned_unchanged():
    r = run("BOLT ZINC PLATED M10")
    assert r.status == "conforms" and r.text == "BOLT ZINC PLATED M10"


def test_idempotent():
    for d in ("m10 bolt zinc plated", "the nut s/steel m12", "washer galvanised 8mm", "bolt stainless steel galvanised m10"):
        for ml in (40, 20, 14):
            first = run(d, max_len=ml)
            if first.text is None:
                continue
            assert run(first.text, max_len=ml).text == first.text, (d, ml)


def test_unknown_tokens_are_kept_and_reported():
    r = run("bolt blorf m10")
    assert "BLORF" in r.text and r.unknown == ["blorf"]


def test_stopwords_are_dropped_and_listed():
    r = run("the nut of m10")
    assert r.text == "NUT M10" and r.dropped == ["the", "of"]


def test_material_description_unchanged_for_existing_callers():
    cases = {"stainless  steel bolt": "SS BOLT", "Galvanised pipe": "GALV PIPE", "zinc plated nut": "ZP NUT",
             "grade 8": "GR 8", "diameter 10 millimetre": "DIA 10 MM", "5 kilogram": "5 KG", "plain": "PLAIN", "": ""}
    for src, want in cases.items():
        assert material_description(src) == want
    assert material_description("stainless steel", Terms({}, {}, frozenset(), frozenset())) == "STAINLESS STEEL"
    assert BUILT_IN_TERMS.abbreviations["grade"] == "GR"


def test_token_diff_finds_replacements_only():
    assert token_diff("S/STEEL BOLT M10", "SS BOLT M10") == [("S/STEEL", "SS")]
    assert token_diff("BOLT M10", "BOLT M10 ZINC") == []                     # an insertion
    assert token_diff("A B C D E", "X") == []                                # a block of more than three tokens
