"""Offline, deterministic format and checksum validators for reference data. Each takes the raw string, returns bool.

Standalone (no import from checks.types) so checks/types/format_check.py can register them without a cycle. Existing
validators (IBAN, EU VAT, national IDs) stay in format_check; these fill the gaps: UK VAT, ZA VAT shape, US EIN, IN
GSTIN, AU ABN, BR CNPJ, BIC, LEI, E.164, and ISO country / currency / unit codes.
"""
from __future__ import annotations

import re

from checks.enrichment.reference import (ISO_COUNTRIES, ISO_CURRENCIES, LEGACY_CURRENCIES, POSTAL,
                                          REGIONS, SAP_COUNTRY_EXTRA)


def _plain(s: str) -> str:
    return re.sub(r"[\s.\-/]", "", str(s)).upper()


def valid_uk_vat(s: str) -> bool:
    """GB VAT: 9 digits with the HMRC mod-97 check (old and 55-offset new style), 12 with branch, or GD/HA + 3."""
    v = _plain(s)
    v = v[2:] if v.startswith("GB") else v
    if re.fullmatch(r"(GD[0-4]\d\d|HA[5-9]\d\d)", v):
        return True
    if not re.fullmatch(r"\d{9}(\d{3})?", v):
        return False
    total = sum(int(d) * w for d, w in zip(v[:7], range(8, 1, -1)))
    check = int(v[7:9])
    return (total + check) % 97 == 0 or (total + check + 55) % 97 == 0


def valid_za_vat(s: str) -> bool:
    """ZA VAT vendor number: 10 digits starting with 4 (SARS). Shape only: no check digit specification is held."""
    return bool(re.fullmatch(r"4\d{9}", _plain(s).removeprefix("ZA")))


_EIN_BAD_PREFIX = {"00", "07", "08", "09", "17", "18", "19", "28", "29", "49", "69", "70", "78", "79", "89", "96", "97"}


def valid_us_ein(s: str) -> bool:
    """US EIN: 9 digits (NN-NNNNNNN) with an IRS-assigned prefix. No check digit exists."""
    v = _plain(s)
    return bool(re.fullmatch(r"\d{9}", v)) and v[:2] not in _EIN_BAD_PREFIX


_B36 = "0123456789ABCDEFGHIJKLMNOPQRSTUVWXYZ"


def valid_in_gstin(s: str) -> bool:
    """IN GSTIN: state code + PAN + entity + Z + base-36 check character."""
    v = _plain(s)
    if not re.fullmatch(r"(0[1-9]|[1-2]\d|3[0-8]|9[79])[A-Z]{5}\d{4}[A-Z][1-9A-Z]Z[0-9A-Z]", v):
        return False
    total = 0
    for i, c in enumerate(v[:14]):
        p = _B36.index(c) * (1 if i % 2 == 0 else 2)
        total += p // 36 + p % 36
    return _B36[(36 - total % 36) % 36] == v[14]


def valid_au_abn(s: str) -> bool:
    """AU ABN: 11 digits, first digit less one, weighted sum divisible by 89."""
    v = _plain(s)
    if not re.fullmatch(r"\d{11}", v):
        return False
    d = [int(c) for c in v]
    d[0] -= 1
    return sum(a * w for a, w in zip(d, (10, 1, 3, 5, 7, 9, 11, 13, 15, 17, 19))) % 89 == 0


_CNPJ_W = [6, 5, 4, 3, 2, 9, 8, 7, 6, 5, 4, 3, 2]


def valid_br_cnpj(s: str) -> bool:
    """BR CNPJ: 14 digits, two mod-11 check digits, not a repeated digit."""
    v = _plain(s)
    if not re.fullmatch(r"\d{14}", v) or len(set(v)) == 1:
        return False
    d = [int(c) for c in v]

    def dv(n: int) -> int:
        r = sum(a * b for a, b in zip(d[:n], _CNPJ_W[13 - n:])) % 11
        return 0 if r < 2 else 11 - r

    return dv(12) == d[12] and dv(13) == d[13]


def valid_bic(s: str) -> bool:
    """ISO 9362 BIC: 4 letter bank, ISO country, 2 location, optional 3 branch."""
    v = _plain(s)
    return bool(re.fullmatch(r"[A-Z]{6}[A-Z0-9]{2}([A-Z0-9]{3})?", v)) and (
        v[4:6] in ISO_COUNTRIES or v[4:6] in SAP_COUNTRY_EXTRA)


def valid_lei(s: str) -> bool:
    """ISO 17442 LEI: 18 alphanumerics, 2 check digits, ISO 7064 mod 97-10."""
    v = _plain(s)
    return bool(re.fullmatch(r"[A-Z0-9]{18}\d{2}", v)) and int("".join(str(int(c, 36)) for c in v)) % 97 == 1


def valid_e164(s: str) -> bool:
    return bool(re.fullmatch(r"\+[1-9]\d{7,14}", str(s).strip()))


def valid_iso_country(s: str) -> bool:
    v = str(s).strip()
    return v in ISO_COUNTRIES or v in SAP_COUNTRY_EXTRA


def valid_iso_currency(s: str) -> bool:
    v = str(s).strip()
    return v in ISO_CURRENCIES or v in LEGACY_CURRENCIES


def valid_iso_uom(s: str) -> bool:
    # ponytail: shape of a UN/ECE Rec 20 code (2-3 upper case alphanumerics), not membership of the ~2,000-code list.
    return bool(re.fullmatch(r"[A-Z0-9]{2,3}", str(s).strip()))


def valid_postcode(value: str, land1: str) -> bool:
    """True when the country has no bundled shape (not checkable) or the value fits it."""
    rx = POSTAL.get(str(land1).strip().upper())
    return rx is None or bool(rx.fullmatch(str(value).strip().upper()))


def valid_region(value: str, land1: str) -> bool:
    known = REGIONS.get(str(land1).strip().upper())
    return known is None or str(value).strip().upper() in known


FORMATS = {
    "uk_vat": valid_uk_vat, "za_vat": valid_za_vat, "us_ein": valid_us_ein, "in_gstin": valid_in_gstin,
    "au_abn": valid_au_abn, "br_cnpj": valid_br_cnpj, "bic": valid_bic, "lei": valid_lei, "e164": valid_e164,
    "iso_country": valid_iso_country, "iso_currency": valid_iso_currency, "iso_uom": valid_iso_uom,
}
