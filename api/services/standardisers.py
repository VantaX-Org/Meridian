"""South African data standardisation functions.

Pure Python — no database access, no LLM calls.
"""

import re
from dataclasses import dataclass
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from api.services.country_normalisers import UnitTable


def title_case(name: str) -> str:
    """SA company name casing.

    Capitalise first letter of each word.  Preserve uppercase for PTY, LTD, CC,
    NPC, SOC, RF.  Keep lowercase for: and, of, the, in, t/a.
    Wrap PTY/LTD in canonical parenthesised form via legal_suffix.
    """
    if not name or not name.strip():
        return name

    preserve_upper = {"PTY", "LTD", "CC", "NPC", "SOC", "RF"}
    keep_lower = {"and", "of", "the", "in", "t/a"}

    words = name.split()
    result: list[str] = []
    for i, word in enumerate(words):
        upper = word.upper()
        if upper in preserve_upper:
            result.append(upper)
        elif word.lower() in keep_lower and i != 0:
            result.append(word.lower())
        else:
            result.append(word.capitalize())

    out = " ".join(result)
    return legal_suffix(out)


def legal_suffix(name: str) -> str:
    """Normalise SA legal entity variants to canonical form."""
    if not name or not name.strip():
        return name

    replacements: list[tuple[str, str]] = [
        (r"\bproprietary\s+limited\b", "(Pty) Ltd"),
        (r"\bpty\.?\s*ltd\.?", "(Pty) Ltd"),
        (r"\(pty\)\s*ltd\.?", "(Pty) Ltd"),
        (r"\bclose\s+corporation\b", "CC"),
        (r"\bnon[\s-]?profit\s+company\b", "NPC"),
    ]

    result = name
    for pattern, replacement in replacements:
        result = re.sub(pattern, replacement, result, flags=re.IGNORECASE)

    return result


def sa_phone_number(phone: str) -> str:
    """Format SA phone numbers to +27 XX XXX XXXX."""
    if not phone:
        return phone

    digits = re.sub(r"\D", "", phone)

    if len(digits) == 11 and digits.startswith("27"):
        return f"+27 {digits[2:4]} {digits[4:7]} {digits[7:11]}"
    if len(digits) == 10 and digits.startswith("0"):
        digits = "27" + digits[1:]
        return f"+27 {digits[2:4]} {digits[4:7]} {digits[7:11]}"

    return phone


def country_code(country: str) -> str:
    """Map common SA-region country names to ISO 3166-1 alpha-2 codes."""
    if not country:
        return country

    mapping: dict[str, str] = {
        "south africa": "ZA",
        "rsa": "ZA",
        "sa": "ZA",
        "za": "ZA",
        "namibia": "NA",
        "botswana": "BW",
        "zimbabwe": "ZW",
        "mozambique": "MZ",
        "zambia": "ZM",
        "kenya": "KE",
        "nigeria": "NG",
    }

    result = mapping.get(country.strip().lower())
    return result if result else country.strip().upper()


_UOM_MAP: dict[str, str] = {
    "each": "EA",
    "pcs": "EA",
    "piece": "EA",
    "unit": "EA",
    "ea": "EA",
    "kg": "KG",
    "kgs": "KG",
    "kilogram": "KG",
    "g": "G",
    "gram": "G",
    "grams": "G",
    "l": "L",
    "lt": "L",
    "ltr": "L",
    "litre": "L",
    "liter": "L",
    "ml": "ML",
    "millilitre": "ML",
    "m": "M",
    "metre": "M",
    "meter": "M",
    "m2": "M2",
    "sqm": "M2",
    "square metre": "M2",
    "m3": "M3",
    "cbm": "M3",
    "cubic metre": "M3",
}


def sap_uom(uom: str) -> str:
    """SAP Unit of Measure normalisation."""
    if not uom:
        return uom

    result = _UOM_MAP.get(uom.strip().lower())
    return result if result else uom.strip().upper()


def validate_sa_id(id_number: str) -> dict:
    """Validate a 13-digit South African ID number.

    Extracts DOB, gender, citizenship and validates via Luhn mod-10 checksum.
    """
    if not id_number or not id_number.strip():
        return {"valid": False, "dob": None, "gender": None, "citizenship": None, "error": "empty"}

    digits = id_number.strip()
    if len(digits) != 13 or not digits.isdigit():
        return {"valid": False, "dob": None, "gender": None, "citizenship": None, "error": "must be 13 digits"}

    # Extract DOB (YYMMDD)
    yy, mm, dd = int(digits[0:2]), int(digits[2:4]), int(digits[4:6])
    year = 2000 + yy if yy <= 30 else 1900 + yy
    dob_str = f"{year:04d}-{mm:02d}-{dd:02d}"

    # Basic date validation
    if mm < 1 or mm > 12 or dd < 1 or dd > 31:
        return {"valid": False, "dob": None, "gender": None, "citizenship": None, "error": "invalid date in ID"}

    # Gender
    gender_code = int(digits[6:10])
    gender = "Male" if gender_code >= 5000 else "Female"

    # Citizenship
    cit_digit = int(digits[10])
    citizenship = "SA citizen" if cit_digit == 0 else "permanent resident" if cit_digit == 1 else None
    if citizenship is None:
        return {"valid": False, "dob": dob_str, "gender": gender, "citizenship": None, "error": "invalid citizenship digit"}

    # Luhn mod-10 checksum
    total = 0
    for i, d in enumerate(digits):
        n = int(d)
        if i % 2 == 1:  # 0-indexed: odd positions are doubled
            n *= 2
            if n > 9:
                n -= 9
        total += n

    if total % 10 != 0:
        return {"valid": False, "dob": dob_str, "gender": gender, "citizenship": citizenship, "error": "checksum failed"}

    return {"valid": True, "dob": dob_str, "gender": gender, "citizenship": citizenship, "error": None}


def validate_sa_bank_branch(branch_code: str) -> dict:
    """Validate against SA universal branch codes."""
    if not branch_code:
        return {"valid": False, "bank": None}

    code = branch_code.strip()
    mapping: dict[str, str] = {
        "250655": "FNB",
        "198765": "Nedbank",
        "051001": "Standard Bank",
        "632005": "ABSA",
        "470010": "Capitec",
        "679000": "African Bank",
        "430000": "Investec",
    }

    bank = mapping.get(code)
    return {"valid": bank is not None, "bank": bank}


# (governed phrase, approved abbreviation): the seven built-in words, seeded per tenant as normalisation_terms
_ABBREVIATIONS: tuple[tuple[str, str], ...] = (
    ("stainless steel", "SS"),
    ("galvanised", "GALV"),
    ("zinc plated", "ZP"),
    ("grade", "GR"),
    ("diameter", "DIA"),
    ("millimetre", "MM"),
    ("kilogram", "KG"),
)


@dataclass(frozen=True)
class Terms:
    preferred: dict[str, str]        # variant phrase (lower, single spaced) -> governed phrase
    abbreviations: dict[str, str]    # governed phrase (lower) -> approved shorter form
    nouns: frozenset[str]
    stopwords: frozenset[str]


BUILT_IN_TERMS = Terms({}, {p: a for p, a in _ABBREVIATIONS}, frozenset(), frozenset())


def material_description(desc: str, terms: Terms | None = None) -> str:
    """Uppercase, normalise spaces, apply abbreviations for material descriptions. ``terms`` is the tenant's word
    list; without it the seven built-in abbreviations apply."""
    if not desc:
        return desc

    result = desc.upper().strip()
    result = re.sub(r"\s+", " ", result)
    for phrase, abbr in (terms or BUILT_IN_TERMS).abbreviations.items():
        pattern = r"\s+".join(re.escape(w) for w in phrase.upper().split())
        result = re.sub(rf"\b{pattern}\b", abbr, result)
    return result


# ── Description templates (docs/phase2/W2-semantic-spec.md section 9.2) ──────────────────────────────────────────

FIELD_SOURCES = ("MARA.GROES", "MARA.NORMT", "MARA.WRKST", "MARA.MFRPN", "T023T.WGBEZ")
PART_KINDS = ("noun", "modifier", "attribute", "literal")
_MAX_PHRASE = 4


@dataclass(frozen=True)
class RenderResult:
    text: str | None
    status: str                      # 'conforms' | 'normalised' | 'reordered' | 'shortened' | 'too_long' | 'no_noun'
    parts: list[dict]                # [{part, value, source}]
    unknown: list[str]               # tokens no term or unit explains
    dropped: list[str]


def tokenise(desc: str) -> list[str]:
    return (desc or "").split()


def apply_terms(tokens: list[str], terms: Terms) -> list[str]:
    """Replace every variant phrase by its governed phrase; governed phrases, nouns and abbreviations stay whole."""
    known = set(terms.abbreviations) | set(terms.nouns)
    low = [t.lower() for t in tokens]
    out: list[str] = []
    i = 0
    while i < len(tokens):
        for n in range(min(_MAX_PHRASE, len(tokens) - i), 0, -1):
            phrase = " ".join(low[i:i + n])
            if phrase in terms.preferred:
                out.append(terms.preferred[phrase])
            elif n > 1 and phrase in known:
                out.append(phrase)
            else:
                continue
            i += n
            break
        else:
            out.append(tokens[i])
            i += 1
    return out


def _has_digit(t: str) -> bool:
    return any(c.isdigit() for c in t)


def _is_unit(tok: str, units) -> bool:
    if units is None:
        return False
    from api.services.country_normalisers import normalise_unit
    return normalise_unit(tok, units).status in ("unchanged", "normalised")


def parse_description(desc: str, template: dict, terms: Terms, units: "UnitTable | None") -> dict:
    """Split a description into a noun, modifiers and attributes. Nothing is lost: stopwords go to ``dropped``,
    unexplained tokens stay as modifiers and are listed in ``unknown``."""
    toks = apply_terms(tokenise(desc), terms)
    nouns = terms.nouns
    abbr_vals = {v.lower() for v in terms.abbreviations.values()}
    noun: tuple[int, str] | None = None
    mods: list[tuple[int, str]] = []
    attrs: list[tuple[int, str]] = []
    dropped: list[str] = []
    unknown: list[str] = []
    for i, t in enumerate(toks):
        k = t.lower()
        if k in terms.stopwords:
            dropped.append(t)
        elif _has_digit(t) or (i and _has_digit(toks[i - 1]) and _is_unit(t, units)):
            attrs.append((i, t))
        elif noun is None and (k in nouns if nouns else k.isalpha()):
            noun = (i, t)
        else:
            mods.append((i, t))
            if not (k in terms.abbreviations or k in abbr_vals or k in nouns
                    or k in {v.lower() for v in terms.preferred.values()}):
                unknown.append(t)
    return {"source": desc, "tokens": toks, "noun": noun, "modifiers": mods, "attrs": attrs,
            "dropped": dropped, "unknown": unknown}


def _case(text: str, how: str, keep: set[str]) -> str:
    if how == "as_is":
        return text
    if text.lower() in keep:
        return text
    if how == "title":
        return " ".join(w if _has_digit(w) else w.capitalize() for w in text.split(" "))
    return text.upper()


def render_description(template: dict, attrs: dict[str, str], parsed: dict, terms: Terms, max_len: int) -> RenderResult:
    """Build the governed description. Order of shortening: approved abbreviations (last part first), then optional
    parts from the end; a token is never cut."""
    parts_spec = template.get("parts") or []
    case, sep = template.get("case", "upper"), template.get("separator", " ")
    max_len = min(int(template.get("max_len") or max_len), max_len)
    keep = {v.lower() for v in terms.abbreviations.values()}
    if any(p.get("part") == "noun" and p.get("required", True) for p in parts_spec) and parsed["noun"] is None:
        return RenderResult(None, "no_noun", [], parsed["unknown"], parsed["dropped"])

    used: set[int] = set()
    segs: list[dict] = []          # {part, source, required, toks: [(src_idx|None, text)]}

    def take(items, source, part, required):
        used.update(i for i, _ in items)
        segs.append({"part": part, "source": source, "required": required, "toks": [(i, t) for i, t in items]})

    for p in parts_spec:
        kind, src = p.get("part"), p.get("source", "token")
        required = bool(p.get("required", kind == "noun"))
        if kind == "literal":
            if p.get("value"):
                segs.append({"part": kind, "source": "literal", "required": required, "toks": [(None, str(p["value"]))]})
        elif kind == "noun" and parsed["noun"]:
            take([parsed["noun"]], "token", kind, required)
        elif src in FIELD_SOURCES:
            val = (attrs or {}).get(src)
            if val and val.strip():
                ft = apply_terms(tokenise(val), terms)
                fl = {x.lower() for x in ft}
                covered = [(i, t) for i, t in parsed["modifiers"] + parsed["attrs"] if t.lower() in fl]
                used.update(i for i, _ in covered)
                segs.append({"part": kind, "source": src, "required": required, "toks": [(None, t) for t in ft]})
            elif kind in ("modifier", "attribute"):
                pool = parsed["modifiers" if kind == "modifier" else "attrs"]
                take([x for x in pool if x[0] not in used], "token", kind, required)
        elif kind in ("modifier", "attribute"):
            pool = parsed["modifiers" if kind == "modifier" else "attrs"]
            items = [x for x in pool if x[0] not in used]
            if kind == "attribute" and p.get("unit") and items and items[-1][1].replace(".", "", 1).isdigit():
                items = items[:-1] + [(items[-1][0], f"{items[-1][1]}{p['unit']}")]
            take(items, "token", kind, required)
    rest = [x for x in sorted(parsed["modifiers"] + parsed["attrs"]) if x[0] not in used]
    if rest:
        segs.append({"part": "modifier", "source": "token", "required": False, "toks": rest})

    def text_of() -> str:
        return sep.join(" ".join(t for _, t in s["toks"]) for s in segs if s["toks"])

    for s in segs:
        s["toks"] = [(i, _case(t, case, keep) if s["part"] != "literal" else t) for i, t in s["toks"]]
    dropped = list(parsed["dropped"])
    shortened = False
    out = text_of()
    if len(out) > max_len and template.get("abbreviate", True):
        for s in reversed(segs):
            for j in range(len(s["toks"]) - 1, -1, -1):
                i, t = s["toks"][j]
                short = terms.abbreviations.get(t.lower())
                if short is not None:
                    s["toks"][j] = (i, short)
                    shortened = True
                    if len(text_of()) <= max_len:
                        break
            if len(text_of()) <= max_len:
                break
    for s in reversed(list(segs)):
        if len(text_of()) <= max_len:
            break
        if not s["required"] and s["toks"]:
            dropped.extend(t for _, t in s["toks"] if _ is not None)
            segs.remove(s)
            shortened = True
    out = text_of()
    parts = [{"part": s["part"], "value": " ".join(t for _, t in s["toks"]), "source": s["source"]} for s in segs]
    if len(out) > max_len:
        return RenderResult(None, "too_long", parts, parsed["unknown"], dropped)
    flat = [i for s in segs for i, _ in s["toks"] if i is not None]
    if shortened:
        status = "shortened"
    elif out == parsed["source"]:
        status = "conforms"
    elif flat != sorted(flat):
        status = "reordered"
    else:
        status = "normalised"
    return RenderResult(out, status, parts, parsed["unknown"], dropped)


def token_diff(before: str, after: str) -> list[tuple[str, str]]:
    """(variant phrase, steward's phrase) for each replaced block of at most three tokens on each side."""
    import difflib

    a, b = tokenise(before), tokenise(after)
    sm = difflib.SequenceMatcher(None, [x.lower() for x in a], [x.lower() for x in b], autojunk=False)
    return [(" ".join(a[i1:i2]), " ".join(b[j1:j2])) for tag, i1, i2, j1, j2 in sm.get_opcodes()
            if tag == "replace" and i2 - i1 <= 3 and j2 - j1 <= 3]
