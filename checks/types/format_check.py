"""Deterministic check-digit / format-mask validation.

These are mathematical standards (ISO 13616 IBAN mod-97, GS1 GTIN mod-10,
ISO/IEC 7812 Luhn), not invented heuristics — a value either satisfies the
algorithm or it does not. No SAP config, no LLM, no network. Each validator
takes a single string and returns True when valid.

Null handling follows the engine-wide rule: null detection is null_check's job
alone, so blanks are excluded from the denominator here.
"""

import re

import pandas as pd

from checks.base import BaseCheck, Evaluation, is_blank


def valid_iban(s: str) -> bool:
    """ISO 13616 IBAN: move the first 4 chars to the end, map letters to
    digits (A=10..Z=35), the whole number mod 97 must equal 1."""
    s = s.strip().replace(" ", "").upper()
    if len(s) < 5 or len(s) > 34 or not s[:2].isalpha() or not s[2:4].isdigit():
        return False
    rearranged = s[4:] + s[:4]
    digits = []
    for ch in rearranged:
        if ch.isdigit():
            digits.append(ch)
        elif "A" <= ch <= "Z":
            digits.append(str(ord(ch) - 55))
        else:
            return False  # space/punctuation inside the body — invalid
    return int("".join(digits)) % 97 == 1


def valid_gtin(s: str) -> bool:
    """GS1 GTIN-8/12/13/14 (also EAN/UPC): mod-10 with 3,1,3,1… weighting
    applied right-to-left over the body, check digit is the last position."""
    s = s.strip()
    if not s.isdigit() or len(s) not in (8, 12, 13, 14):
        return False
    *body, check = [int(c) for c in s]
    total = sum(d * (3 if i % 2 == 0 else 1) for i, d in enumerate(reversed(body)))
    return (10 - (total % 10)) % 10 == check


def valid_luhn(s: str) -> bool:
    """ISO/IEC 7812 Luhn (payment cards, some national IDs): double every
    second digit from the right, subtract 9 if >9, sum mod 10 must be 0."""
    s = s.strip().replace(" ", "")
    if not s.isdigit() or len(s) < 2:
        return False
    total = 0
    for i, ch in enumerate(reversed(s)):
        d = int(ch)
        if i % 2 == 1:
            d *= 2
            if d > 9:
                d -= 9
        total += d
    return total % 10 == 0


# ── National identifiers ─────────────────────────────────────────────────────
# Each validator checks the published shape and check digit of one national
# number. Customary separators (space . - /) are ignored; anything else fails.

def _plain(s: str) -> str:
    return re.sub(r"[ .\-/]", "", s.strip().upper())


def _weighted(digits: str, weights: list[int]) -> int:
    return sum(int(d) * w for d, w in zip(digits, weights))


def valid_ca_sin(s: str) -> bool:
    """Canada SIN: 9 digits, Luhn."""
    v = _plain(s)
    return len(v) == 9 and valid_luhn(v)


def valid_nl_bsn(s: str) -> bool:
    """Netherlands BSN: 9 digits, 11-proof (weights 9..2, last digit -1)."""
    v = _plain(s)
    return bool(re.fullmatch(r"\d{9}", v)) and (_weighted(v, [9, 8, 7, 6, 5, 4, 3, 2, -1]) % 11 == 0)


def valid_br_cpf(s: str) -> bool:
    """Brazil CPF: 11 digits, two mod-11 check digits; one repeated digit is invalid."""
    v = _plain(s)
    if not re.fullmatch(r"\d{11}", v) or len(set(v)) == 1:
        return False
    for n in (9, 10):
        r = _weighted(v[:n], list(range(n + 1, 1, -1))) * 10 % 11 % 10
        if r != int(v[n]):
            return False
    return True


def valid_es_dni(s: str) -> bool:
    """Spain DNI (8 digits + letter) or NIE (X/Y/Z + 7 digits + letter): number mod 23 selects the letter."""
    v = _plain(s)
    if not re.fullmatch(r"(\d{8}|[XYZ]\d{7})[A-Z]", v):
        return False
    num = int(str("XYZ".find(v[0])) + v[1:8] if v[0] in "XYZ" else v[:8])
    return "TRWAGMYFPDXBNJZSQVHLCKE"[num % 23] == v[8]


def valid_cn_rid(s: str) -> bool:
    """China resident ID: 17 digits + ISO 7064 MOD 11-2 check character (0-9 or X)."""
    v = _plain(s)
    if not re.fullmatch(r"\d{17}[\dX]", v):
        return False
    r = _weighted(v[:17], [7, 9, 10, 5, 8, 4, 2, 1, 6, 3, 7, 9, 10, 5, 8, 4, 2]) % 11
    return "10X98765432"[r] == v[17]


_CF_ODD = dict(zip("0123456789ABCDEFGHIJKLMNOPQRSTUVWXYZ",
                   [1, 0, 5, 7, 9, 13, 15, 17, 19, 21, 1, 0, 5, 7, 9, 13, 15, 17, 19, 21,
                    2, 4, 18, 20, 11, 3, 6, 8, 12, 14, 16, 10, 22, 25, 24, 23]))


def valid_it_cf(s: str) -> bool:
    """Italy codice fiscale: 16 characters, last one is the check letter (odd/even tables, mod 26)."""
    v = _plain(s)
    if not re.fullmatch(r"[A-Z0-9]{15}[A-Z]", v):
        return False
    total = 0
    for i, ch in enumerate(v[:15]):
        if i % 2 == 0:
            total += _CF_ODD[ch]
        else:
            total += int(ch) if ch.isdigit() else ord(ch) - 65
    return chr(65 + total % 26) == v[15]


def valid_fr_nir(s: str) -> bool:
    """France NIR: 13 characters + 2-digit key = 97 - (number mod 97); Corsica 2A/2B count as 19/18."""
    v = _plain(s)
    if not re.fullmatch(r"[1-478]\d{4}(\d{2}|2[AB])\d{6}\d{2}", v):
        return False
    body = v[:13].replace("2A", "19", 1) if v[5:7] == "2A" else v[:13]
    body = body.replace("2B", "18", 1) if v[5:7] == "2B" else body
    return 97 - int(body) % 97 == int(v[13:])


def valid_au_tfn(s: str) -> bool:
    """Australia TFN: 8 or 9 digits, weighted sum mod 11 = 0."""
    v = _plain(s)
    if re.fullmatch(r"\d{9}", v):
        return _weighted(v, [1, 4, 3, 7, 5, 8, 6, 9, 10]) % 11 == 0
    if re.fullmatch(r"\d{8}", v):
        return _weighted(v, [10, 7, 8, 4, 6, 3, 5, 1]) % 11 == 0
    return False


_CURP_CHARS = "0123456789ABCDEFGHIJKLMNÑOPQRSTUVWXYZ"


def valid_mx_curp(s: str) -> bool:
    """Mexico CURP: 18 characters, last digit = (10 - weighted sum mod 10) mod 10, weights 18..2."""
    v = _plain(s)
    if not re.fullmatch(r"[A-ZÑ]{4}\d{6}[HMX][A-Z]{5}[A-Z0-9]\d", v):
        return False
    total = sum(_CURP_CHARS.index(ch) * (18 - i) for i, ch in enumerate(v[:17]))
    return (10 - total % 10) % 10 == int(v[17])


def valid_sg_nric(s: str) -> bool:
    """Singapore NRIC/FIN (S, T, F, G series): weighted digits select the check letter."""
    v = _plain(s)
    if not re.fullmatch(r"[STFG]\d{7}[A-Z]", v):
        return False
    total = _weighted(v[1:8], [2, 7, 6, 5, 4, 3, 2]) + (4 if v[0] in "TG" else 0)
    letters = "JZIHGFEDCBA" if v[0] in "ST" else "XWUTRQPNMLK"
    return letters[total % 11] == v[8]


_VERHOEFF_D = [[0, 1, 2, 3, 4, 5, 6, 7, 8, 9], [1, 2, 3, 4, 0, 6, 7, 8, 9, 5], [2, 3, 4, 0, 1, 7, 8, 9, 5, 6],
               [3, 4, 0, 1, 2, 8, 9, 5, 6, 7], [4, 0, 1, 2, 3, 9, 5, 6, 7, 8], [5, 9, 8, 7, 6, 0, 4, 3, 2, 1],
               [6, 5, 9, 8, 7, 1, 0, 4, 3, 2], [7, 6, 5, 9, 8, 2, 1, 0, 4, 3], [8, 7, 6, 5, 9, 3, 2, 1, 0, 4],
               [9, 8, 7, 6, 5, 4, 3, 2, 1, 0]]
_VERHOEFF_P = [[0, 1, 2, 3, 4, 5, 6, 7, 8, 9], [1, 5, 7, 6, 2, 8, 3, 0, 9, 4], [5, 8, 0, 3, 7, 9, 6, 1, 4, 2],
               [8, 9, 1, 6, 0, 4, 3, 5, 2, 7], [9, 4, 5, 3, 1, 2, 6, 8, 7, 0], [4, 2, 8, 6, 5, 7, 3, 9, 0, 1],
               [2, 7, 9, 3, 8, 0, 6, 4, 1, 5], [7, 0, 4, 6, 9, 1, 3, 2, 5, 8]]


def valid_in_national(s: str) -> bool:
    """India: a PAN (AAAAA9999A, no check digit) or a 12-digit Aadhaar with a Verhoeff check digit."""
    v = _plain(s)
    if re.fullmatch(r"[A-Z]{5}\d{4}[A-Z]", v):
        return True
    if not re.fullmatch(r"[2-9]\d{11}", v):
        return False
    c = 0
    for i, ch in enumerate(reversed(v)):
        c = _VERHOEFF_D[c][_VERHOEFF_P[i % 8][int(ch)]]
    return c == 0


def valid_se_pnr(s: str) -> bool:
    """Sweden personnummer: (YY)YYMMDD + 4 digits (- or + separator), Luhn over the last 10 digits."""
    v = re.sub(r"[ ]", "", s.strip())
    if not re.fullmatch(r"(\d{2})?\d{6}[-+]?\d{4}", v):
        return False
    return valid_luhn(re.sub(r"[-+]", "", v)[-10:])


def valid_no_fnr(s: str) -> bool:
    """Norway fodselsnummer / D-number: 11 digits, two mod-11 check digits."""
    v = _plain(s)
    if not re.fullmatch(r"\d{11}", v):
        return False
    for n, w in ((9, [3, 7, 6, 1, 8, 9, 4, 5, 2]), (10, [5, 4, 3, 2, 7, 6, 5, 4, 3, 2])):
        k = 11 - _weighted(v[:n], w) % 11
        if (0 if k == 11 else k) != int(v[n]):
            return False
    return True


def valid_fi_hetu(s: str) -> bool:
    """Finland henkilotunnus: DDMMYY, century sign, 3 digits, check character (number mod 31)."""
    v = s.strip().upper()
    if not re.fullmatch(r"\d{6}[-+A-FU-Y]\d{3}[0-9A-Y]", v):
        return False
    return "0123456789ABCDEFHJKLMNPRSTUVWXY"[int(v[:6] + v[7:10]) % 31] == v[10]


def valid_pl_pesel(s: str) -> bool:
    """Poland PESEL: 11 digits, weights 1,3,7,9 repeated, check = (10 - sum mod 10) mod 10."""
    v = _plain(s)
    return bool(re.fullmatch(r"\d{11}", v)) and \
        (10 - _weighted(v, [1, 3, 7, 9, 1, 3, 7, 9, 1, 3]) % 10) % 10 == int(v[10])


def valid_be_nn(s: str) -> bool:
    """Belgium national register number: 9 digits + 2-digit key = 97 - (number mod 97); born 2000+ prefixes 2."""
    v = _plain(s)
    if not re.fullmatch(r"\d{11}", v):
        return False
    key = int(v[9:])
    return key in (97 - int(v[:9]) % 97, 97 - int("2" + v[:9]) % 97)


def valid_tr_tckn(s: str) -> bool:
    """Turkey T.C. Kimlik No: 11 digits, first non-zero, two check digits."""
    v = _plain(s)
    if not re.fullmatch(r"[1-9]\d{10}", v):
        return False
    d = [int(c) for c in v]
    return (sum(d[0:9:2]) * 7 - sum(d[1:8:2])) % 10 == d[9] and sum(d[:10]) % 10 == d[10]


def valid_cl_rut(s: str) -> bool:
    """Chile RUT/RUN: body digits + check (0-9 or K), mod 11 with weights 2..7 from the right."""
    v = _plain(s)
    if not re.fullmatch(r"\d{7,8}[\dK]", v):
        return False
    total = sum(int(d) * (2 + i % 6) for i, d in enumerate(reversed(v[:-1])))
    k = 11 - total % 11
    return {11: "0", 10: "K"}.get(k, str(k)) == v[-1]


def valid_ch_ahv(s: str) -> bool:
    """Switzerland AHV/AVS number: 756 + 10 digits, EAN-13 check digit."""
    v = _plain(s)
    return bool(re.fullmatch(r"756\d{10}", v)) and valid_gtin(v)


def valid_ie_ppsn(s: str) -> bool:
    """Ireland PPSN: 7 digits + check letter (+ optional letter A, B, H or W); weighted sum mod 23."""
    v = _plain(s)
    if not re.fullmatch(r"\d{7}[A-W][ABHW]?", v):
        return False
    total = _weighted(v[:7], [8, 7, 6, 5, 4, 3, 2]) + ((ord(v[8]) - 64) * 9 if len(v) == 9 else 0)
    return "WABCDEFGHIJKLMNOPQRSTUV"[total % 23] == v[7]


def valid_ro_cnp(s: str) -> bool:
    """Romania CNP: 13 digits, weights 279146358279, sum mod 11 (10 counts as 1)."""
    v = _plain(s)
    if not re.fullmatch(r"[1-9]\d{12}", v):
        return False
    r = _weighted(v, [2, 7, 9, 1, 4, 6, 3, 5, 8, 2, 7, 9]) % 11
    return (1 if r == 10 else r) == int(v[12])


def valid_jp_mynumber(s: str) -> bool:
    """Japan My Number: 12 digits, check digit from weights 2-7 and 2-6 over the first 11 digits."""
    v = _plain(s)
    if not re.fullmatch(r"\d{12}", v):
        return False
    total = sum(int(d) * (n + 1 if n <= 6 else n - 5) for n, d in enumerate(reversed(v[:11]), start=1))
    r = total % 11
    return (0 if r <= 1 else 11 - r) == int(v[11])


def valid_nz_ird(s: str) -> bool:
    """New Zealand IRD number: 8 or 9 digits in range, mod-11 check digit (secondary weights on 10)."""
    v = _plain(s)
    if not re.fullmatch(r"\d{8,9}", v) or not 10_000_000 < int(v) < 150_000_000:
        return False
    base = v.zfill(9)[:8]
    for w in ([3, 2, 7, 6, 5, 4, 3, 2], [7, 4, 3, 2, 5, 2, 7, 6]):
        r = _weighted(base, w) % 11
        c = 0 if r == 0 else 11 - r
        if c != 10:
            return c == int(v[-1])
    return False


def valid_at_svnr(s: str) -> bool:
    """Austria social insurance number: 3 digits, check digit, DDMMYY; weights 3,7,9,-,5,8,4,2,1,6 mod 11."""
    v = _plain(s)
    if not re.fullmatch(r"[1-9]\d{9}", v):
        return False
    r = _weighted(v[:3] + v[4:], [3, 7, 9, 5, 8, 4, 2, 1, 6]) % 11
    return r != 10 and r == int(v[3])


def valid_cz_rc(s: str) -> bool:
    """Czech/Slovak birth number: 9 digits (born before 1954) or 10 digits divisible by 11
    (or first nine digits mod 11 = 10 with check digit 0)."""
    v = _plain(s)
    if re.fullmatch(r"\d{9}", v):
        return True
    if not re.fullmatch(r"\d{10}", v):
        return False
    return int(v) % 11 == 0 or (int(v[:9]) % 11 == 10 and v[9] == "0")


def valid_th_pid(s: str) -> bool:
    """Thailand personal ID: 13 digits, weights 13..2, check = (11 - sum mod 11) mod 10."""
    v = _plain(s)
    return bool(re.fullmatch(r"\d{13}", v)) and \
        (11 - _weighted(v, list(range(13, 1, -1))) % 11) % 10 == int(v[12])


def _mod11_10(digits: str) -> int:
    """ISO 7064 MOD 11,10 check digit over a digit string."""
    a = 10
    for d in digits:
        a = (a + int(d)) % 10 or 10
        a = a * 2 % 11
    return (11 - a) % 10


def valid_hr_oib(s: str) -> bool:
    """Croatia OIB: 11 digits, ISO 7064 MOD 11,10 check digit."""
    v = _plain(s)
    return bool(re.fullmatch(r"\d{11}", v)) and _mod11_10(v[:10]) == int(v[10])


def valid_fr_siren(s: str) -> bool:
    """France SIREN: 9 digits, Luhn."""
    v = _plain(s)
    return bool(re.fullmatch(r"\d{9}", v)) and valid_luhn(v)


def valid_fr_siret(s: str) -> bool:
    """France SIRET: SIREN + 5-digit establishment number, 14 digits, Luhn.
    La Poste (SIREN 356000000) is the published exception: digit sum mod 5."""
    v = _plain(s)
    if not re.fullmatch(r"\d{14}", v):
        return False
    if v.startswith("356000000"):
        return sum(int(d) for d in v) % 5 == 0
    return valid_luhn(v)


def valid_de_ustid(s: str) -> bool:
    """Germany USt-IdNr: optional DE prefix, 9 digits, ISO 7064 MOD 11,10."""
    v = _plain(s).removeprefix("DE")
    return bool(re.fullmatch(r"[1-9]\d{8}", v)) and _mod11_10(v[:8]) == int(v[8])


def valid_pl_nip(s: str) -> bool:
    """Poland NIP: optional PL prefix, 10 digits, weights 6,5,7,2,3,4,5,6,7 mod 11
    (a remainder of 10 is never issued)."""
    v = _plain(s).removeprefix("PL")
    if not re.fullmatch(r"\d{10}", v):
        return False
    r = _weighted(v, [6, 5, 7, 2, 3, 4, 5, 6, 7]) % 11
    return r != 10 and r == int(v[9])


_USCC = "0123456789ABCDEFGHJKLMNPQRTUWXY"


def valid_cn_uscc(s: str) -> bool:
    """China Unified Social Credit Code (GB 32100-2015): 18 characters from a
    31-character set, check character = (31 - weighted sum mod 31) mod 31."""
    v = _plain(s)
    if len(v) != 18 or any(c not in _USCC for c in v):
        return False
    w = [1, 3, 9, 27, 19, 26, 16, 17, 20, 29, 25, 13, 8, 24, 10, 30, 28]
    total = sum(_USCC.index(c) * x for c, x in zip(v, w))
    return _USCC[(31 - total % 31) % 31] == v[17]


def valid_bg_egn(s: str) -> bool:
    """Bulgaria EGN: 10 digits, weights 2,4,8,5,10,9,7,3,6 mod 11 (10 counts as 0)."""
    v = _plain(s)
    return bool(re.fullmatch(r"\d{10}", v)) and \
        _weighted(v, [2, 4, 8, 5, 10, 9, 7, 3, 6]) % 11 % 10 == int(v[9])


# ── EU VAT numbers (VIES country prefix + national check digit) ─────────────
# eu_vat needs the two-letter VIES prefix (EL for Greece, GR accepted). All 27 member
# states below have their published check-digit rule; any other prefix (XI, EU OSS)
# is checked for shape only (2 to 12 letters/digits) and is not proof of a valid number.
# Where a VAT number can be a personal ID (CZ/SK birth number, LV personal code, RO CNP,
# BG EGN) only the check digit is verified, not the embedded birth date.

def _vat_at(v: str) -> bool:
    """Austria ATU + 8 digits: weights 1,2 alternating (digit sums), check = (10 - (sum + 4) mod 10) mod 10."""
    if not re.fullmatch(r"U\d{8}", v):
        return False
    s = sum(p // 10 + p % 10 for p in (int(d) * (1 + i % 2) for i, d in enumerate(v[1:8])))
    return (10 - (s + 4) % 10) % 10 == int(v[8])


def _vat_be(v: str) -> bool:
    """Belgium: 10 digits (old 9-digit form gets a leading 0), last two = 97 - first eight mod 97."""
    v = "0" + v if len(v) == 9 else v
    return bool(re.fullmatch(r"[01]\d{9}", v)) and 97 - int(v[:8]) % 97 == int(v[8:])


def _vat_dk(v: str) -> bool:
    """Denmark CVR: 8 digits, weights 2,7,6,5,4,3,2,1 sum to a multiple of 11."""
    return bool(re.fullmatch(r"[1-9]\d{7}", v)) and _weighted(v, [2, 7, 6, 5, 4, 3, 2, 1]) % 11 == 0


def _vat_fi(v: str) -> bool:
    """Finland Y-tunnus: 8 digits, weights 7,9,10,5,8,4,2, check = 11 - sum mod 11 (remainder 1 never issued)."""
    if not re.fullmatch(r"\d{8}", v):
        return False
    r = _weighted(v, [7, 9, 10, 5, 8, 4, 2]) % 11
    return r != 1 and (11 - r) % 11 == int(v[7])


def _vat_el(v: str) -> bool:
    """Greece AFM: 9 digits, sum of digit x 2^(8-position) mod 11 mod 10 is the last digit."""
    return bool(re.fullmatch(r"\d{9}", v)) and \
        sum(int(d) * 2 ** (8 - i) for i, d in enumerate(v[:8])) % 11 % 10 == int(v[8])


def _vat_fr(v: str) -> bool:
    """France: 2-character key + SIREN. Numeric key = (12 + 3 x (SIREN mod 97)) mod 97; SIREN is Luhn
    (SIRENs starting 000 are Monaco and carry no Luhn). Letter keys (new scheme) check the SIREN only."""
    if not re.fullmatch(r"[0-9A-HJ-NP-Z]{2}\d{9}", v):
        return False
    if not (v[2:5] == "000" or valid_luhn(v[2:])):
        return False
    return not v[:2].isdigit() or int(v[:2]) == (12 + 3 * (int(v[2:]) % 97)) % 97


def _vat_it(v: str) -> bool:
    """Italy partita IVA: 11 digits, Luhn."""
    return bool(re.fullmatch(r"\d{11}", v)) and valid_luhn(v)


def _vat_lu(v: str) -> bool:
    """Luxembourg: 8 digits, first six mod 89 equal the last two."""
    return bool(re.fullmatch(r"\d{8}", v)) and int(v[:6]) % 89 == int(v[6:])


def _vat_nl(v: str) -> bool:
    """Netherlands: 9 digits + B + 2 digits. Weights 9..2 mod 11 (omzetbelastingnummer) or, for the 2020
    btw-id, ISO 7064 MOD 97-10 over NL + number with letters as 10..35."""
    if not re.fullmatch(r"\d{9}B\d{2}", v):
        return False
    if _weighted(v, [9, 8, 7, 6, 5, 4, 3, 2]) % 11 == int(v[8]):
        return True
    return int("".join(str(ord(c) - 55) if c.isalpha() else c for c in "NL" + v)) % 97 == 1


def _vat_pt(v: str) -> bool:
    """Portugal NIF: 9 digits, weights 9..2, check = 11 - sum mod 11 (10 and 11 become 0)."""
    if not re.fullmatch(r"[1-9]\d{8}", v):
        return False
    c = 11 - _weighted(v, [9, 8, 7, 6, 5, 4, 3, 2]) % 11
    return (0 if c >= 10 else c) == int(v[8])


def _vat_se(v: str) -> bool:
    """Sweden: 10-digit organisation number (Luhn) + 01."""
    return bool(re.fullmatch(r"\d{10}01", v)) and valid_luhn(v[:10])


def _vat_si(v: str) -> bool:
    """Slovenia: 8 digits, weights 8..2, check = 11 - sum mod 11 (10 becomes 0, 11 never issued)."""
    if not re.fullmatch(r"[1-9]\d{7}", v):
        return False
    c = 11 - _weighted(v, [8, 7, 6, 5, 4, 3, 2]) % 11
    return c != 11 and c % 10 == int(v[7])


def _vat_es(v: str) -> bool:
    """Spain NIF: DNI/NIE (mod 23 letter); K/L/M + 7 digits + DNI letter; else a CIF (entity letter + 7 digits +
    Luhn check digit, or the same check as a letter from JABCDEFGHI)."""
    if not re.fullmatch(r"[A-Z0-9]\d{7}[A-Z0-9]", v):
        return False
    if v[0] in "KLM":
        return "TRWAGMYFPDXBNJZSQVHLCKE"[int(v[1:8]) % 23] == v[8]
    if v[0].isdigit() or v[0] in "XYZ":
        return valid_es_dni(v)
    if v[0] not in "ABCDEFGHJNPQRSUVW":
        return False
    c = next(d for d in range(10) if valid_luhn(v[1:8] + str(d)))
    return v[8] in (str(c), "JABCDEFGHI"[c])


_IE_LETTERS = "WABCDEFGHIJKLMNOPQRSTUV"


def _vat_ie(v: str) -> bool:
    """Ireland: 7 digits + check letter (+ optional second letter, weight 9), weights 8..2, mod 23 over W,A..V.
    Old style (digit, letter or + or *, 5 digits, check) is checked as 0 + the 5 digits + the first digit."""
    if re.fullmatch(r"\d{7}[A-W]{1,2}", v):
        body, extra = v[:7], v[8:]
    elif re.fullmatch(r"\d[A-Z+*]\d{5}[A-W]", v):
        body, extra = "0" + v[2:7] + v[0], ""
    else:
        return False
    total = _weighted(body, [8, 7, 6, 5, 4, 3, 2]) + (9 * _IE_LETTERS.index(extra) if extra else 0)
    return _IE_LETTERS[total % 23] == v[7]


def _vat_cz(v: str) -> bool:
    """Czech DIČ: legal entity 8 digits (not starting 9), weights 8..2, check = (11 - sum mod 11) mod 11 (0 becomes 1,
    10 becomes 0); 9 digits starting 6 use the special rule over digits 2-8; other 9/10 digits are a birth number
    (checksum only, the embedded date is not checked)."""
    if re.fullmatch(r"[0-8]\d{7}", v):
        c = (11 - _weighted(v, [8, 7, 6, 5, 4, 3, 2])) % 11
        return (c or 1) % 10 == int(v[7])
    if re.fullmatch(r"6\d{8}", v):
        r = _weighted(v[1:], [8, 7, 6, 5, 4, 3, 2]) % 11
        return (8 - (10 - r) % 11) % 10 == int(v[8])
    return bool(re.fullmatch(r"\d{9,10}", v)) and valid_cz_rc(v)


def _vat_sk(v: str) -> bool:
    """Slovakia IČ DPH: 10 digits divisible by 11, or a birth number (same check, date not checked)."""
    return bool(re.fullmatch(r"\d{10}", v)) and valid_cz_rc(v)


def _vat_hu(v: str) -> bool:
    """Hungary: 8 digits, weights 9,7,3,1,9,7,3,1 sum to a multiple of 10."""
    return bool(re.fullmatch(r"\d{8}", v)) and _weighted(v, [9, 7, 3, 1, 9, 7, 3, 1]) % 10 == 0


def _vat_lt(v: str) -> bool:
    """Lithuania PVM: 9 digits (8th is 1) or 12 digits (11th is 1); weights 1..9 repeating mod 11, if 10 then weights
    3..9,1,2 repeating; 10 becomes 0."""
    if not re.fullmatch(r"\d{7}1\d|\d{10}1\d", v):
        return False
    c = sum((1 + i % 9) * int(d) for i, d in enumerate(v[:-1])) % 11
    if c == 10:
        c = sum((1 + (i + 2) % 9) * int(d) for i, d in enumerate(v[:-1])) % 11
    return c % 10 == int(v[-1])


def _vat_lv(v: str) -> bool:
    """Latvia PVN: 11 digits. Legal entity (first digit > 3): weights 9,1,4,8,3,10,2,5,7,6,1 sum mod 11 = 3. Personal
    code: (1 + weights 10,5,8,4,2,1,6,3,7,9) mod 11 mod 10 is the last digit (birth date not checked)."""
    if not re.fullmatch(r"\d{11}", v):
        return False
    if v[0] > "3":
        return _weighted(v, [9, 1, 4, 8, 3, 10, 2, 5, 7, 6, 1]) % 11 == 3
    return (1 + _weighted(v, [10, 5, 8, 4, 2, 1, 6, 3, 7, 9])) % 11 % 10 == int(v[10])


def _vat_ee(v: str) -> bool:
    """Estonia KMKR: 9 digits, weights 3,7,1 repeating sum to a multiple of 10."""
    return bool(re.fullmatch(r"\d{9}", v)) and _weighted(v, [3, 7, 1, 3, 7, 1, 3, 7, 1]) % 10 == 0


_CY_ODD = [1, 0, 5, 7, 9, 13, 15, 17, 19, 21]


def _vat_cy(v: str) -> bool:
    """Cyprus: 8 digits (not starting 12) + check letter A-Z: odd positions mapped 0-9 to 1,0,5,7,9,13,15,17,19,21,
    even positions as-is, sum mod 26."""
    if not re.fullmatch(r"\d{8}[A-Z]", v) or v.startswith("12"):
        return False
    total = sum(_CY_ODD[int(d)] for d in v[0:8:2]) + sum(int(d) for d in v[1:8:2])
    return chr(65 + total % 26) == v[8]


def _vat_mt(v: str) -> bool:
    """Malta: 8 digits (no leading 0), weights 3,4,6,7,8,9,10,1 sum to a multiple of 37."""
    return bool(re.fullmatch(r"[1-9]\d{7}", v)) and _weighted(v, [3, 4, 6, 7, 8, 9, 10, 1]) % 37 == 0


def _vat_ro(v: str) -> bool:
    """Romania CIF: 2 to 10 digits (no leading 0), left-padded to 10, weights 7,5,3,2,1,7,5,3,2, check =
    sum x 10 mod 11 mod 10. A 13-digit CNP is checked as a CNP (checksum only)."""
    if re.fullmatch(r"\d{13}", v):
        return valid_ro_cnp(v)
    if not re.fullmatch(r"[1-9]\d{1,9}", v):
        return False
    return 10 * _weighted(v[:-1].zfill(9), [7, 5, 3, 2, 1, 7, 5, 3, 2]) % 11 % 10 == int(v[-1])


def _vat_bg(v: str) -> bool:
    """Bulgaria: 9 digits (legal entity) weights 1..8 mod 11, if 10 then weights 3..10, 10 becomes 0. 10 digits: an
    EGN, a foreigner number (weights 21,19,17,13,11,9,7,3,1 mod 10) or others (11 - weights 4,3,2,7,6,5,4,3,2 mod 11)."""
    if re.fullmatch(r"\d{9}", v):
        c = _weighted(v, [1, 2, 3, 4, 5, 6, 7, 8]) % 11
        if c == 10:
            c = _weighted(v, [3, 4, 5, 6, 7, 8, 9, 10]) % 11
        return c % 10 == int(v[8])
    return bool(re.fullmatch(r"\d{10}", v)) and (
        valid_bg_egn(v)
        or _weighted(v, [21, 19, 17, 13, 11, 9, 7, 3, 1]) % 10 == int(v[9])
        or (11 - _weighted(v, [4, 3, 2, 7, 6, 5, 4, 3, 2])) % 11 == int(v[9]))


_EU_VAT = {
    "AT": _vat_at, "BE": _vat_be, "DK": _vat_dk, "FI": _vat_fi, "EL": _vat_el, "FR": _vat_fr, "IT": _vat_it,
    "LU": _vat_lu, "NL": _vat_nl, "PT": _vat_pt, "SE": _vat_se, "SI": _vat_si,
    "DE": lambda v: valid_de_ustid(v), "PL": lambda v: valid_pl_nip(v), "HR": lambda v: valid_hr_oib(v),
    "ES": _vat_es, "IE": _vat_ie, "CZ": _vat_cz, "SK": _vat_sk, "HU": _vat_hu, "LT": _vat_lt, "LV": _vat_lv,
    "EE": _vat_ee, "CY": _vat_cy, "MT": _vat_mt, "RO": _vat_ro, "BG": _vat_bg,
}
EU_VAT_CHECKSUM_COUNTRIES = tuple(sorted(_EU_VAT))


def valid_eu_vat(s: str) -> bool:
    """EU VAT number with VIES prefix: the national check digit where published, else shape only."""
    v = _plain(s)
    cc, rest = ("EL" if v[:2] == "GR" else v[:2]), v[2:]
    if not re.fullmatch(r"[A-Z]{2}", cc):
        return False
    rule = _EU_VAT.get(cc)
    return rule(rest) if rule else bool(re.fullmatch(r"[A-Z0-9]{2,12}", rest))


VALIDATORS = {
    "iban": valid_iban,
    "gtin": valid_gtin,
    "ean": valid_gtin,   # EAN-13/8 are GTINs — same algorithm
    "upc": valid_gtin,   # UPC-A is GTIN-12
    "luhn": valid_luhn,
    "ca_sin": valid_ca_sin,
    "nl_bsn": valid_nl_bsn,
    "br_cpf": valid_br_cpf,
    "es_dni": valid_es_dni,
    "cn_rid": valid_cn_rid,
    "it_cf": valid_it_cf,
    "fr_nir": valid_fr_nir,
    "au_tfn": valid_au_tfn,
    "mx_curp": valid_mx_curp,
    "sg_nric": valid_sg_nric,
    "in_national": valid_in_national,
    "se_pnr": valid_se_pnr,
    "no_fnr": valid_no_fnr,
    "fi_hetu": valid_fi_hetu,
    "pl_pesel": valid_pl_pesel,
    "be_nn": valid_be_nn,
    "tr_tckn": valid_tr_tckn,
    "cl_rut": valid_cl_rut,
    "ch_ahv": valid_ch_ahv,
    "ie_ppsn": valid_ie_ppsn,
    "ro_cnp": valid_ro_cnp,
    "jp_mynumber": valid_jp_mynumber,
    "nz_ird": valid_nz_ird,
    "at_svnr": valid_at_svnr,
    "cz_rc": valid_cz_rc,
    "th_pid": valid_th_pid,
    "hr_oib": valid_hr_oib,
    "bg_egn": valid_bg_egn,
    "fr_siren": valid_fr_siren,
    "fr_siret": valid_fr_siret,
    "de_ustid": valid_de_ustid,
    "pl_nip": valid_pl_nip,
    "cn_uscc": valid_cn_uscc,
    "eu_vat": valid_eu_vat,
}


# Which identifier each country validator checks. tax_id: a taxpayer or company register number; national_id: a
# personal identity or social security number. A few serve as both (cl_rut, ie_ppsn, hr_oib) and count for both.
VALIDATOR_KINDS: dict[str, tuple[str, ...]] = {
    "ca_sin": ("national_id",), "nl_bsn": ("national_id",), "br_cpf": ("national_id", "tax_id"),
    "es_dni": ("national_id",), "cn_rid": ("national_id",), "it_cf": ("national_id", "tax_id"),
    "fr_nir": ("national_id",), "au_tfn": ("tax_id",), "mx_curp": ("national_id",), "sg_nric": ("national_id",),
    "in_national": ("national_id",), "se_pnr": ("national_id",), "no_fnr": ("national_id",),
    "fi_hetu": ("national_id",), "pl_pesel": ("national_id",), "be_nn": ("national_id",), "tr_tckn": ("national_id",),
    "cl_rut": ("national_id", "tax_id"), "ch_ahv": ("national_id",), "ie_ppsn": ("national_id", "tax_id"),
    "ro_cnp": ("national_id",), "jp_mynumber": ("national_id",), "nz_ird": ("tax_id",), "at_svnr": ("national_id",),
    "cz_rc": ("national_id",), "th_pid": ("national_id",), "hr_oib": ("national_id", "tax_id"),
    "bg_egn": ("national_id",), "fr_siren": ("tax_id",), "fr_siret": ("tax_id",), "de_ustid": ("tax_id",),
    "pl_nip": ("tax_id",), "cn_uscc": ("tax_id",),
}

# Countries whose bank accounts are IBANs, so valid_iban checks them. Deliberately only the countries certain to be
# in the SWIFT IBAN registry (EU and EEA, the UK, Switzerland and a few others); a country missing here is reported
# as uncovered rather than guessed.
IBAN_COUNTRIES = frozenset(
    "AT BE BG HR CY CZ DK EE FI FR DE GR HU IE IT LV LT LU MT NL PL PT RO SK SI ES SE IS LI NO GB CH TR SA AE".split())

# Formats with no authoritative public specification held here, so no validator is written for them. The coverage
# report names them so the gap is visible instead of silent.
NO_SPEC: dict[tuple[str, str], str] = {
    ("ZA", "national_id"): "South African ID number: the check digit is widely described but no Home Affairs "
                           "specification is held, so it is not validated",
    ("ZA", "tax_id"): "SARS income tax and VAT numbers: no published SARS format specification is held",
    ("ZA", "bank"): "no IBAN in South Africa; account check digits are per bank (bank CDV tables are not public)",
    ("BW", "national_id"): "Omang number: no published format specification from the Botswana registry is held",
    ("BW", "tax_id"): "BURS TIN: no published format specification is held",
    ("BW", "bank"): "no IBAN in Botswana; account numbers are per-bank formats",
    ("NA", "national_id"): "Namibian ID number: no published format specification is held",
    ("NA", "tax_id"): "NamRA TIN: no published format specification is held",
    ("NA", "bank"): "no IBAN in Namibia; account numbers are per-bank formats",
    ("MZ", "national_id"): "Mozambican BI number: no published format specification is held",
    ("MZ", "tax_id"): "NUIT: no published check-digit specification is held",
    ("MZ", "bank"): "Mozambique's IBAN registry status and the NIB check digits are not verified here",
}

ID_TYPES = ("tax_id", "national_id", "bank")


def validator_coverage(countries) -> list[dict]:
    """Cross the validator registry with the countries in the data: one row per country and identifier type (tax_id,
    national_id, bank) saying whether a check-digit validator covers it, which ones, or why not. Countries may be
    ISO alpha-2 or alpha-3 (SAP LAND1 or SuccessFactors codes); blanks are skipped, order follows the input."""
    from api.services.contact_verify import country2

    by_country: dict[tuple[str, str], list[str]] = {}
    for name, kinds in VALIDATOR_KINDS.items():
        for kind in kinds:
            by_country.setdefault((name.split("_", 1)[0].upper(), kind), []).append(name)
    rows: list[dict] = []
    seen: set[str] = set()
    for raw in countries:
        iso2 = country2(raw)
        if not iso2 or iso2 in seen:
            continue
        seen.add(iso2)
        for kind in ID_TYPES:
            names = ["iban"] if kind == "bank" and iso2 in IBAN_COUNTRIES else by_country.get((iso2, kind), [])
            reason = None if names else NO_SPEC.get((iso2, kind), "no validator in the registry")
            rows.append({"country": str(raw).strip().upper(), "iso2": iso2, "id_type": kind, "covered": bool(names),
                         "validators": names, "reason": reason})
    return rows


class FormatCheck(BaseCheck):
    """Non-blank values must satisfy a published check-digit standard."""

    check_class = "format_check"

    def evaluate(self, df: pd.DataFrame) -> Evaluation:
        field = self.rule["field"]
        fmt = str(self.rule.get("format", "")).lower()
        validator = VALIDATORS.get(fmt)
        if validator is None:
            raise ValueError(f"Unknown format '{fmt}' (known: {sorted(VALIDATORS)})")
        populated = ~is_blank(df[field])
        valid = df[field].astype("string").map(lambda v: isinstance(v, str) and validator(v))
        return Evaluation(populated, ~valid.astype(bool), {"format": fmt}, invalid_values_field=field)


if __name__ == "__main__":
    # Runnable check — real reference values from the published standards.
    assert valid_iban("GB82 WEST 1234 5698 7654 32")
    assert not valid_iban("GB82 WEST 1234 5698 7654 31")  # last digit wrong
    assert valid_gtin("4006381333931")    # EAN-13 textbook example
    assert not valid_gtin("4006381333932")
    assert valid_gtin("036000291452")     # UPC-A (GTIN-12)
    assert valid_luhn("4539148803436467")
    assert not valid_luhn("4539148803436468")
    # national identifiers — published specimen numbers, then one changed digit
    for fmt, good, bad in [
        ("ca_sin", "046 454 286", "046 454 287"), ("nl_bsn", "111222333", "111222334"),
        ("br_cpf", "111.444.777-35", "111.444.777-36"), ("es_dni", "12345678Z", "12345678A"),
        ("es_dni", "X1234567L", "X1234567M"), ("cn_rid", "11010519491231002X", "110105194912310021"),
        ("it_cf", "RSSMRA85T10A562S", "RSSMRA85T10A562T"), ("fr_nir", "255081416802538", "255081416802539"),
        ("au_tfn", "123456782", "123456783"), ("mx_curp", "HEGG560427MVZRRL04", "HEGG560427MVZRRL05"),
        ("sg_nric", "S1234567D", "S1234567E"), ("sg_nric", "G1234567X", "G1234567W"),
        ("in_national", "234123412346", "234123412347"), ("se_pnr", "811218-9876", "811218-9877"),
        ("no_fnr", "01010101006", "01010101007"), ("fi_hetu", "131052-308T", "131052-308U"),
        ("pl_pesel", "44051401359", "44051401358"), ("be_nn", "85.07.30-033.28", "85.07.30-033.29"),
        ("tr_tckn", "10000000146", "10000000147"), ("cl_rut", "12.345.678-5", "12.345.678-K"),
        ("ch_ahv", "756.9217.0769.85", "756.9217.0769.86"), ("ie_ppsn", "1234567T", "1234567A"),
        ("ro_cnp", "1800101221144", "1800101221145"), ("jp_mynumber", "123456789018", "123456789019"),
        ("nz_ird", "49091850", "49091851"), ("at_svnr", "1237010180", "1238010180"),
        ("cz_rc", "7103192745", "7103192746"), ("th_pid", "1101700207030", "1101700207031"),
        ("hr_oib", "69435151530", "69435151531"), ("bg_egn", "7523169263", "7523169264"),
        # synthetic numbers built for these tests, not issued identifiers
        ("fr_siren", "123 456 782", "123 456 783"), ("fr_siret", "123 456 782 00010", "123 456 782 00011"),
        ("fr_siret", "35600000000015", "35600000000016"), ("de_ustid", "DE123456788", "DE123456789"),
        ("pl_nip", "PL 123-456-32-18", "123-456-32-17"), ("cn_uscc", "91350100M00012345T", "91350100M00012345U"),
    ]:
        assert VALIDATORS[fmt](good), (fmt, good)
        assert not VALIDATORS[fmt](bad), (fmt, bad)
    assert valid_in_national("ABCPE1234F")      # a PAN carries no check digit
    assert not valid_br_cpf("111.111.111-11")   # one repeated digit
    # null/blank excluded, not failed
    df = pd.DataFrame({"IBAN": ["GB82 WEST 1234 5698 7654 32", None, "BAD"]})
    res = FormatCheck({"id": "F1", "field": "IBAN", "format": "iban"}).run(df)
    assert res.affected_count == 1 and res.total_count == 2 and res.pass_rate == 50.0
    print("format_check self-check OK")
