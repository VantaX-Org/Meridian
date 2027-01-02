"""PII field exclusion module.

SAP fields whose VALUES must never appear in LLM prompts.
All AI services import PII_EXCLUDED_FIELDS and strip these before prompt construction.

Redaction keys on both the column header and, when known, the SAP field the column maps to: an upload's
header is often a business word ("Vendor name", "Bank account") rather than the SAP field name (NAME1, BANKN),
so matching on SAP names alone let a non-SAP header through.
"""

import re
from collections.abc import Iterable

PII_EXCLUDED_FIELDS: set[str] = {
    # Business Partner personal data
    "BNAME", "NAME1", "NAME2", "NAME3", "NAME4",
    "STRAS", "ORT01", "ORT02", "TELF1", "TELFX",
    "SMTP_ADDR", "STCD1", "STCD2",
    # Financial / banking
    "BANKN", "BKONT", "IBAN",
    # HR / employee
    "NACHN", "VORNA", "GBDAT", "NATIO",
}

# Words in a free-text header that mark personal data (matched as whole words of the header).
PII_HEADER_WORDS: frozenset[str] = frozenset({
    "NAME", "NAMES", "FIRSTNAME", "LASTNAME", "SURNAME", "FORENAME", "STREET", "ADDRESS", "CITY", "TOWN",
    "POSTCODE", "POSTAL", "ZIP", "PHONE", "TELEPHONE", "TEL", "MOBILE", "FAX", "EMAIL", "MAIL", "IBAN", "BANK",
    "ACCOUNT", "SWIFT", "BIC", "TAX", "VAT", "BIRTH", "BIRTHDAY", "DOB", "NATIONALITY", "PASSPORT", "SSN",
    "SALARY", "PAY", "WAGE",
    # special-category data (GDPR art. 9, POPIA s26)
    "GENDER", "SEX", "MARITAL", "RELIGION", "RELIGIOUS", "ETHNIC", "ETHNICITY", "RACE", "RACIAL", "DISABILITY",
    "DISABLED", "HEALTH", "MEDICAL", "NATIONALID", "IDNUMBER",
})

_WORD_SPLIT = re.compile(r"[^A-Z0-9]+")
_CAMEL = re.compile(r"(?<=[a-z0-9])(?=[A-Z])")


def _parts(name: str) -> tuple[str, str]:
    """('LFA1', 'NAME1') from 'LFA1.NAME1'; ('', 'NAME1') from 'name1'."""
    n = (name or "").strip().upper()
    table, _, field = n.rpartition(".")
    return table, field


def is_pii_field(field: str | None) -> bool:
    """True for an SAP field (``FIELD`` or ``TABLE.FIELD``) whose values are personal data."""
    if not field:
        return False
    table, name = _parts(field)
    if name in PII_EXCLUDED_FIELDS:
        return True
    from checks.profiling import is_sensitive

    return is_sensitive(table, name)


def is_pii_header(header: str | None) -> bool:
    """True when a column header names personal data: an SAP PII field, or a business word such as "Vendor name"
    or "bankAccount"."""
    if not header:
        return False
    if is_pii_field(header):
        return True
    words = [w for w in _WORD_SPLIT.split(_CAMEL.sub(" ", header.strip()).upper()) if w]
    # 'NationalId' / 'National ID' also match as one word (NATIONALID).
    return bool(PII_HEADER_WORDS.intersection(words)) or "".join(words) in PII_HEADER_WORDS


def sanitise_for_prompt(field_name: str, value: object, mapped_field: str | None = None) -> str:
    """Return '[REDACTED]' if the field (by its header name or the SAP field it maps to) is PII, else str(value)
    truncated to 200 chars."""
    if is_pii_header(field_name) or is_pii_field(mapped_field):
        return "[REDACTED]"
    return str(value)[:200] if value is not None else "null"


# -- Value shape -------------------------------------------------------------------------------------------------
# A header says little ("Col7"), so a column is also judged by what its sample values look like. Shapes only: these
# patterns decide "treat as personal"; they never leave this module.
_VALUE_PII = (
    re.compile(r"^[^@\s]+@[^@\s]+\.[A-Za-z]{2,}$"),                    # e-mail
    re.compile(r"^[A-Za-z]{2}\d{2}[A-Za-z0-9]{10,30}$"),                 # IBAN
    re.compile(r"^\+?[\d][\d\s().\-/]{7,}$"),                           # phone or long formatted number
    re.compile(r"^\d{9,}$"),                                            # tax, ID or account number
)
_NAMEISH = re.compile(r"^[A-Z][a-z]+(?:[ '\-][A-Z][a-z]+)+$")           # "Anna Muller", "Jean-Luc Picard"

# The value shapes that never occur in counts, shapes or prose, so a prompt token of one of them is a record value
# (llm/gate.py). Phone and name shapes are left out: dates and words of the trade ("Business Partner") match them.
RECORD_VALUE_SHAPES: dict[str, re.Pattern[str]] = {
    "e-mail address": _VALUE_PII[0],
    "IBAN": _VALUE_PII[1],
    "key, ID or account number (9 or more digits)": _VALUE_PII[3],
}


def is_pii_value(value: object) -> bool:
    """True when one value is shaped like personal data: e-mail, IBAN, phone, long digit run, or a capitalised
    multi-word name."""
    t = str(value).strip() if value is not None else ""
    return bool(t) and (any(p.match(t) for p in _VALUE_PII) or bool(_NAMEISH.match(t)))


def column_is_personal(header: str | None, values: Iterable[object] = (),
                       mapped_field: str | None = None) -> bool:
    """Fail-safe verdict for one column. A saved mapping can only tighten: the mapped SAP field, the header words or
    any non-blank value shaped like PII each make the column personal."""
    if is_pii_field(mapped_field) or is_pii_header(header):
        return True
    return any(is_pii_value(v) for v in values)
