"""Bundled reference data for offline enrichment. Static, no network, no tenant data.

ISO 3166-1 alpha-2 (249 officially assigned codes), ISO 4217 currency codes, regional code lists for the countries
whose SAP region keys equal the national postal abbreviation, postal-code shapes and street-suffix expansions.
"""
from __future__ import annotations

import re

ISO_COUNTRIES = frozenset("""
AD AE AF AG AI AL AM AO AQ AR AS AT AU AW AX AZ BA BB BD BE BF BG BH BI BJ BL BM BN BO BQ BR BS BT BV BW BY BZ
CA CC CD CF CG CH CI CK CL CM CN CO CR CU CV CW CX CY CZ DE DJ DK DM DO DZ EC EE EG EH ER ES ET FI FJ FK FM FO FR
GA GB GD GE GF GG GH GI GL GM GN GP GQ GR GS GT GU GW GY HK HM HN HR HT HU ID IE IL IM IN IO IQ IR IS IT JE JM JO JP
KE KG KH KI KM KN KP KR KW KY KZ LA LB LC LI LK LR LS LT LU LV LY MA MC MD ME MF MG MH MK ML MM MN MO MP MQ MR MS MT
MU MV MW MX MY MZ NA NC NE NF NG NI NL NO NP NR NU NZ OM PA PE PF PG PH PK PL PM PN PR PS PT PW PY QA RE RO RS RU RW
SA SB SC SD SE SG SH SI SJ SK SL SM SN SO SR SS ST SV SX SY SZ TC TD TF TG TH TJ TK TL TM TN TO TR TT TV TW TZ UA UG
UM US UY UZ VA VC VE VG VI VN VU WF WS YE YT ZA ZM ZW
""".split())
# SAP's T005 also carries XK (Kosovo, user-assigned in ISO 3166). Accepted, not counted as ISO-assigned.
SAP_COUNTRY_EXTRA = frozenset({"XK"})

ISO_CURRENCIES = frozenset("""
AED AFN ALL AMD ANG AOA ARS AUD AWG AZN BAM BBD BDT BGN BHD BIF BMD BND BOB BRL BSD BTN BWP BYN BZD CAD CDF CHF CLP
CNY COP CRC CUP CVE CZK DJF DKK DOP DZD EGP ERN ETB EUR FJD FKP GBP GEL GHS GIP GMD GNF GTQ GYD HKD HNL HTG HUF IDR
ILS INR IQD IRR ISK JMD JOD JPY KES KGS KHR KMF KPW KRW KWD KYD KZT LAK LBP LKR LRD LSL LYD MAD MDL MGA MKD MMK MNT
MOP MRU MUR MVR MWK MXN MYR MZN NAD NGN NIO NOK NPR NZD OMR PAB PEN PGK PHP PKR PLN PYG QAR RON RSD RUB RWF SAR SBD
SCR SDG SEK SGD SHP SLE SOS SRD SSP STN SVC SYP SZL THB TJS TMT TND TOP TRY TTD TWD TZS UAH UGX USD UYU UZS VES VND
VUV WST XAF XCD XOF XPF YER ZAR ZMW ZWG
""".split())
# Withdrawn codes still found in old SAP currency tables: accepted by validation, flagged by ``currency_status``.
LEGACY_CURRENCIES = frozenset("HRK ZWL SLL VEF MRO STD BYR GHC MZM TRL ZMK".split())

# Region keys that SAP stores as the national abbreviation (T005S BLAND).
REGIONS = {
    "US": frozenset("AL AK AZ AR CA CO CT DE DC FL GA HI ID IL IN IA KS KY LA ME MD MA MI MN MS MO MT NE NV NH NJ NM NY "
                    "NC ND OH OK OR PA RI SC SD TN TX UT VT VA WA WV WI WY PR GU VI AS MP".split()),
    "CA": frozenset("AB BC MB NB NL NS NT NU ON PE QC SK YT".split()),
    "AU": frozenset("ACT NSW NT QLD SA TAS VIC WA".split()),
}

# Postal-code shapes by country (fullmatch, after upper-casing). Countries absent here are not checked.
POSTAL = {c: re.compile(p) for c, p in {
    "ZA": r"\d{4}", "US": r"\d{5}(-\d{4})?", "CA": r"[A-Z]\d[A-Z] ?\d[A-Z]\d", "DE": r"\d{5}", "FR": r"\d{5}",
    "GB": r"[A-Z]{1,2}\d[A-Z\d]? ?\d[A-Z]{2}", "NL": r"\d{4} ?[A-Z]{2}", "AU": r"\d{4}", "IN": r"\d{6}",
    "BR": r"\d{5}-?\d{3}", "AT": r"\d{4}", "BE": r"\d{4}", "CH": r"\d{4}", "DK": r"\d{4}", "ES": r"\d{5}",
    "IT": r"\d{5}", "NO": r"\d{4}", "PL": r"\d{2}-\d{3}", "PT": r"\d{4}-\d{3}", "SE": r"\d{3} ?\d{2}",
    "NZ": r"\d{4}", "JP": r"\d{3}-?\d{4}", "MX": r"\d{5}", "MZ": r"\d{4}",
}.items() if p}

# English street-suffix abbreviations expanded for English-address countries only.
STREET_ABBR = {"st": "Street", "rd": "Road", "ave": "Avenue", "av": "Avenue", "dr": "Drive", "ln": "Lane",
               "blvd": "Boulevard", "cres": "Crescent", "ct": "Court", "pl": "Place", "hwy": "Highway",
               "cl": "Close", "sq": "Square", "pde": "Parade", "tce": "Terrace"}
ENGLISH_ADDRESS = frozenset("ZA GB US AU NZ IE CA".split())

# SAP internal unit -> ISO / UN-ECE Rec 20 code, for the units whose SAP key differs from the ISO code.
UOM_ISO = {"PC": "PCE", "ST": "PCE", "KG": "KGM", "G": "GRM", "L": "LTR", "M": "MTR", "CM": "CMT", "MM": "MMT",
           "KM": "KMT", "M2": "MTK", "M3": "MTQ", "H": "HUR", "MIN": "MIN", "S": "SEC", "TO": "TNE", "BOX": "BX",
           "PAL": "PF", "KWH": "KWH", "EA": "EA", "PAK": "PK", "DZ": "DZN"}
