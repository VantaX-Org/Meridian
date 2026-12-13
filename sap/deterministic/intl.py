"""Country-aware phone and postcode standardisation (ZA, DE, US/CA, GB, AU, NL, FR, ...).

Pure and null-tolerant like the rest of sap.deterministic. A number or code that cannot be made
canonical returns "" so a key pass drops the record instead of pairing on junk.
"""

from __future__ import annotations

import re

# ISO country -> (calling code, national trunk prefix to drop). Unlisted countries keep the digits they have.
CALLING: dict[str, tuple[str, str]] = {
    "ZA": ("27", "0"), "NA": ("264", "0"), "BW": ("267", ""), "MZ": ("258", ""), "ZM": ("260", "0"),
    "ZW": ("263", "0"), "DE": ("49", "0"), "AT": ("43", "0"), "CH": ("41", "0"), "NL": ("31", "0"),
    "BE": ("32", "0"), "FR": ("33", "0"), "ES": ("34", ""), "IT": ("39", ""), "PT": ("351", ""),
    "GB": ("44", "0"), "IE": ("353", "0"), "US": ("1", "1"), "CA": ("1", "1"), "AU": ("61", "0"),
    "NZ": ("64", "0"), "IN": ("91", "0"), "JP": ("81", "0"), "CN": ("86", "0"), "AE": ("971", "0"),
    "SE": ("46", "0"), "NO": ("47", ""), "DK": ("45", ""), "PL": ("48", ""),
}
_EXT = re.compile(r"(?:ext\.?|extension|x|#)\s*\d+\s*$", re.I)
_TRUNK_IN_BRACKETS = re.compile(r"\(\s*0\s*\)")


def phone_e164(value: object, country: object = None) -> str:
    """E.164 digits with a leading '+': "(011) 555 0100" ZA, "+27 (0)11 555 0100" and "0027115550100" agree."""
    s = "" if value is None else str(value).strip()
    if not s:
        return ""
    s = _EXT.sub("", s)
    s = _TRUNK_IN_BRACKETS.sub("", s)  # "+44 (0)20 ..." : the (0) is dropped when dialled from abroad
    international = s.startswith("+") or s.startswith("00")
    digits = re.sub(r"\D", "", s)
    if s.startswith("00"):
        digits = digits[2:]
    cc, trunk = CALLING.get(str(country or "").strip().upper(), ("", ""))
    if not international:
        if not cc:
            return ""  # national number of an unknown country cannot be made canonical
        if trunk and digits.startswith(trunk):
            digits = digits[len(trunk):]
        digits = cc + digits
    elif cc and digits.startswith(cc + "0") and cc != "1":
        digits = cc + digits[len(cc) + 1:]  # +27 011 ... written with the trunk 0 kept
    return "+" + digits if 7 <= len(digits) <= 15 else ""


_ALNUM = re.compile(r"[^0-9A-Z]")
# country -> (digits, zero-pad) for pure-numeric postcodes
_NUMERIC_PC = {"ZA": 4, "DE": 5, "FR": 5, "ES": 5, "IT": 5, "AU": 4, "NL": 4, "BE": 4, "AT": 4, "CH": 4,
               "US": 5, "DK": 4, "NO": 4, "SE": 5, "NZ": 4, "BW": 0, "NA": 0}


def postcode(value: object, country: object = None) -> str:
    """Comparable postcode: GB "sw1a 1aa" -> SW1A1AA, US ZIP+4 -> ZIP5, DE/ZA/AU padded to width, NL "1234 ab" -> 1234AB."""
    s = _ALNUM.sub("", ("" if value is None else str(value)).upper())
    c = str(country or "").strip().upper()
    if not s:
        return ""
    if c in _NUMERIC_PC and _NUMERIC_PC[c] and s.isdigit():
        w = _NUMERIC_PC[c]
        return (s[:w] if c == "US" else s).zfill(w)  # ZIP+4 keeps the 5; a dropped leading zero is restored
    return s
