"""Cleaning Engine — detects cleaning candidates across 5 categories.

Near-duplicate records are scored by the match pipeline (workers/tasks/run_match.py).
Pure detection — no database writes, returns candidate dicts for bulk insert.
"""

import logging
from datetime import datetime, timezone

import numpy as np
import pandas as pd

from api.services.country_normalisers import (
    normalise_phone, normalise_postcode, normalise_tax_number, phone_e164, postcode,
    resolve_land1, tax_number,
)
from api.services.standardisers import (
    Terms,
    country_code,
    material_description,
    parse_description,
    render_description,
    sa_phone_number,
    sap_uom,
    title_case,
    validate_sa_bank_branch,
    validate_sa_id,
)

logger = logging.getLogger("meridian.cleaning")

# Column name patterns — includes SAP technical field names so detection works
# with both mapped (friendly) names and raw SAP TABLE.FIELD names.
_NAME_COLS = [
    "name", "partner_name", "vendor_name", "customer_name", "bp_name",
    "name_org1", "name1", "name2", "mcod1", "firstname", "lastname",
    "first_name", "last_name", "vorna", "nachn", "sname",
]
_PHONE_COLS = [
    "phone", "telephone", "tel", "phone_number", "tel_number",
    "telf1", "telf2", "mobile", "cell",
]
_COUNTRY_COLS = ["country", "country_code", "land1", "land", "nation"]
_UOM_COLS = ["uom", "base_unit", "base_uom", "meins", "gewei", "unit_of_measure", "unit"]
_EMAIL_COLS = ["email", "smtp_addr", "email_address", "e_mail", "contact_email"]
_ID_COLS = ["id_number", "sa_id", "national_id"]
_VAT_COLS = ["vat_number", "vat_no", "stceg"]
_POSTCODE_COLS = ["postal_code", "post_code", "postcode", "post_code1", "pstlz", "zip"]
_BRANCH_COLS = ["branch_code", "bank_branch", "bankl"]
_DESC_COLS = [
    "description", "material_description", "maktx", "txt50", "eqktx",
    "text", "desc", "goal_description",
]
_MTART_COLS = ["material_type", "mtart"]
_LANG_COLS = ["language", "spras"]
_UNIT_FIELD_COLS = ["meins", "bstme", "gewei", "voleh", "meabm", "meinh"]   # MARA / MARM unit fields
_UNIT_ROLE = {"gewei": "mass", "voleh": "volume", "meabm": "length"}
_ATTR_COLS = {"MARA.GROES": ["groes"], "MARA.NORMT": ["normt"], "MARA.WRKST": ["wrkst"], "MARA.MFRPN": ["mfrpn"]}
_UOM_TYPES = (
    "customer", "vendor", "business_partner", "accounts_payable", "accounts_receivable", "sd_customer_master",
    "material", "production_planning", "mm_purchasing", "plant_maintenance", "asset_accounting", "sd_sales_orders",
    "ewms_stock", "ewms_transfer_orders", "batch_management", "transport_management", "fleet_management",
)
_DESC_TYPES = ("material", "production_planning", "mm_purchasing")
_PAYMENT_COLS = ["payment_terms", "zterm"]
_CURRENCY_COLS = ["currency", "waers", "curr", "currency_code"]
_MATERIAL_GROUP_COLS = ["material_group", "matkl"]
_BASE_UNIT_COLS = ["base_unit", "meins", "base_uom"]
_ACTIVITY_COLS = [
    "last_activity", "modified_date", "last_changed", "aedat", "laeda",
    "created_at", "erdat", "start_date", "hire_date", "effective_date",
]
_STATUS_COLS = [
    "status", "block_status", "sperr", "mstae", "employment_type",
    "approval_status", "is_active", "active",
]
_TERMINATION_COLS = ["termination_date", "term_date"]
_STOCK_COLS = ["stock_quantity", "labst", "stock", "bestq"]
_PRICE_COLS = ["price", "stprs", "verpr", "salary", "net_pay", "amount", "cost"]
_AMOUNT_COLS = [
    "price", "stprs", "salary", "net_pay", "amount", "cost",
    "weight", "ntgew", "quantity", "menge", "kwmeng", "bestq",
]
_PK_COLS = [
    "partner", "lifnr", "kunnr", "matnr", "equnr", "userid",
    "pernr", "employee_id", "candidate_id", "anln1", "saknr",
    "ebeln", "vbeln", "tanum", "charg", "lgpla",
]


def _row_land1(row: pd.Series, country_col: str | None) -> str | None:
    """Resolved SAP country key for a row, or None when absent."""
    if not country_col:
        return None
    v = row.get(country_col)
    return None if v is None or pd.isna(v) else resolve_land1(str(v))


def _find_col(df: pd.DataFrame, candidates: list[str]) -> str | None:
    """Find first matching column name (case-insensitive).

    Also strips SAP table prefixes: 'BUT000.NAME_ORG1' matches 'name_org1'.
    """
    cols_lower = {c.lower(): c for c in df.columns}
    # Build stripped map: "BUT000.NAME_ORG1" → "name_org1" → original column name
    cols_stripped: dict[str, str] = {}
    for c in df.columns:
        if "." in c:
            stripped = c.split(".", 1)[1].lower()
            cols_stripped[stripped] = c

    for candidate in candidates:
        cl = candidate.lower()
        if cl in cols_lower:
            return cols_lower[cl]
        if cl in cols_stripped:
            return cols_stripped[cl]
    return None


def _text(s: pd.Series) -> pd.Series:
    """The column as text, blanks for missing values, in the compact string dtype (no per-row Python strings)."""
    if not (s.dtype == object or pd.api.types.is_string_dtype(s)):
        s = s.astype(str)
    return s.fillna("")


def _record_keys(df: pd.DataFrame) -> pd.Series:
    """``_record_key`` for every row at once, indexed by row position. Only a row without a key value takes the
    slower fallback of ``_record_key``."""
    pk = _find_col(df, _PK_COLS)
    if pk:
        keys = _text(df[pk]).reset_index(drop=True)
        need = np.flatnonzero(df[pk].isna().to_numpy())
    else:
        keys = pd.Series([""] * len(df), dtype=object)
        need = np.arange(len(df))
    for i in need:
        first = df.iat[i, 0] if len(df.columns) else None
        keys.iat[i] = str(first).strip() if first is not None and pd.notna(first) and str(first).strip() else str(df.index[i])
    return keys


def _groups(frame: pd.DataFrame) -> tuple[np.ndarray, np.ndarray]:
    """(group code per row, first row of each group) over the distinct combinations of the frame's columns. Each
    column is factorised first, so no row is ever compared as a tuple of strings."""
    combined = np.zeros(len(frame), dtype=np.int64)
    for c in frame.columns:
        codes, uniques = pd.factorize(frame[c], sort=False)
        combined = combined * (len(uniques) + 1) + (codes + 1)
    _, first, inv = np.unique(combined, return_index=True, return_inverse=True)
    return inv, first


def _record_key(row: pd.Series, df: pd.DataFrame) -> str:
    """Build a record key from the first plausible key column or index."""
    actual = _find_col(df, _PK_COLS)
    if actual and pd.notna(row.get(actual)):
        return str(row[actual])
    # Fallback: try first column if it looks like an ID
    if len(df.columns) > 0:
        first_val = row.get(df.columns[0])
        if pd.notna(first_val) and str(first_val).strip():
            return str(first_val).strip()
    return str(row.name)


class CleaningEngine:
    """Detect cleaning candidates across five categories."""

    def detect_candidates(
        self,
        df: pd.DataFrame,
        object_type: str,
        version_id: str,
        tenant_id: str,
        norm=None,
    ) -> list[dict]:
        """Run all five detection categories. Returns candidate dicts for cleaning_queue. ``norm`` is a
        ``normalisation.NormContext``: with it, units and descriptions are normalised against the system's own unit
        table, the description templates and the word list (docs/phase2/W2-semantic-spec.md section 9.4)."""
        candidates: list[dict] = []
        norm_cands: list[dict] = []
        handled: set = set()
        if norm is not None:
            try:
                norm_cands, handled = self._normalise(df, object_type, version_id, tenant_id, norm)
            except Exception as e:
                logger.warning(f"detect_normalisation failed: {e}")

        try:
            candidates.extend(self.detect_duplicates(df, object_type, version_id, tenant_id))
        except Exception as e:
            logger.warning(f"detect_duplicates failed: {e}")

        try:
            candidates.extend(self.detect_standardisation_issues(df, object_type, version_id, tenant_id,
                                                                 norm=norm, skip_desc=handled))
        except Exception as e:
            logger.warning(f"detect_standardisation_issues failed: {e}")
        candidates.extend(norm_cands)

        try:
            candidates.extend(self.detect_enrichment_gaps(df, object_type, version_id, tenant_id))
        except Exception as e:
            logger.warning(f"detect_enrichment_gaps failed: {e}")

        try:
            candidates.extend(self.detect_validation_errors(df, object_type, version_id, tenant_id))
        except Exception as e:
            logger.warning(f"detect_validation_errors failed: {e}")

        try:
            candidates.extend(self.detect_lifecycle_issues(df, object_type, version_id, tenant_id))
        except Exception as e:
            logger.warning(f"detect_lifecycle_issues failed: {e}")

        return candidates

    def detect_duplicates(
        self,
        df: pd.DataFrame,
        object_type: str,
        version_id: str,
        tenant_id: str,
    ) -> list[dict]:
        """Category 1: exact primary-key duplicates. Near-duplicates are scored by the
        match pipeline (workers/tasks/run_match.py), which blocks the whole frame."""
        results: list[dict] = []

        # Phase 1: Exact duplicate detection on primary key (applies to all modules)
        pk_col = _find_col(df, _PK_COLS)
        if pk_col:
            dupes = df[df[pk_col].duplicated(keep=False) & df[pk_col].notna()]
            if not dupes.empty:
                for pk_val, group in dupes.groupby(pk_col):
                    if len(group) < 2:
                        continue
                    rows_list = list(group.iterrows())
                    for g in range(1, len(rows_list)):
                        idx_a, row_a = rows_list[0]
                        idx_b, row_b = rows_list[g]
                        key_a = str(pk_val)
                        key_b = f"{pk_val}_dup{g}"
                        merge_preview: dict[str, dict] = {}
                        for col in df.columns:
                            va = row_a.get(col)
                            vb = row_b.get(col)
                            sa = str(va) if pd.notna(va) else ""
                            sb = str(vb) if pd.notna(vb) else ""
                            survivor = sa if len(sa) >= len(sb) else sb
                            merge_preview[col] = {"a": sa, "b": sb, "survivor": survivor}
                        results.append({
                            "object_type": object_type,
                            "status": "detected",
                            "record_key": f"{key_a}|{key_b}",
                            "record_data_before": {"record_a": key_a, "record_b": key_b},
                            "record_data_after": None,
                            "confidence": 98,
                            "rule_id": None,
                            "version_id": version_id,
                            "tenant_id": tenant_id,
                            "priority": 80,
                            "merge_preview": merge_preview,
                            "match_method": "exact_pk",
                            "match_fields": {pk_col: {"a": str(pk_val), "b": str(pk_val), "method": "exact_pk"}},
                            "category": "dedup",
                        })

        return results

    def detect_standardisation_issues(
        self,
        df: pd.DataFrame,
        object_type: str,
        version_id: str,
        tenant_id: str,
        norm=None,
        skip_desc: set | None = None,
    ) -> list[dict]:
        """Category 2: Apply standardisers and flag differences. With ``norm`` the unit pair is left to
        ``detect_normalisation`` and the description pair skips the rows a template already handled."""
        results: list[dict] = []
        word_terms = None
        if norm is not None:
            word_terms = norm.terms.get(norm.language)

        # Map columns to standardiser functions — base set applies to all modules
        mappings: list[tuple[list[str], callable, int]] = [
            (_COUNTRY_COLS, country_code, 90),
        ]
        # Country-aware: picked per row from the record's country field (LAND1 /
        # COUNTRY). Without a country, phones keep the legacy SA behaviour.
        country_mappings: list[tuple[list[str], callable, int]] = [
            (_PHONE_COLS, lambda v, c: phone_e164(v, c) if c else sa_phone_number(v), 90),
            (_POSTCODE_COLS, postcode, 85),
            (_VAT_COLS, tax_number, 85),
        ]
        country_col = _find_col(df, _COUNTRY_COLS)

        # ECC master data — names, UOM, descriptions
        if object_type in ("customer", "vendor", "business_partner",
                           "accounts_payable", "accounts_receivable",
                           "sd_customer_master"):
            mappings.append((_NAME_COLS, lambda v: title_case(v), 75))
            mappings.append((_UOM_COLS, sap_uom, 85))

        if object_type in ("material", "production_planning", "mm_purchasing"):
            mappings.append((_DESC_COLS, (lambda v: material_description(v, word_terms)) if norm is not None
                             else material_description, 80))
            mappings.append((_UOM_COLS, sap_uom, 85))

        # ECC operations — UOM for quantities
        if object_type in ("plant_maintenance", "asset_accounting",
                           "sd_sales_orders"):
            mappings.append((_UOM_COLS, sap_uom, 85))

        # SuccessFactors — names and phones
        if object_type in ("employee_central", "recruiting_onboarding"):
            mappings.append((_NAME_COLS, lambda v: title_case(v), 75))

        # Warehouse — UOM standardisation
        if object_type in ("ewms_stock", "ewms_transfer_orders",
                           "batch_management", "transport_management",
                           "fleet_management"):
            mappings.append((_UOM_COLS, sap_uom, 85))

        if norm is not None:   # units are normalised against the system's table by detect_normalisation
            mappings = [m for m in mappings if m[0] is not _UOM_COLS]
        all_mappings = [(c, f, n, False) for c, f, n in mappings]
        all_mappings += [(c, f, n, True) for c, f, n in country_mappings]
        for col_candidates, func, confidence, by_country in all_mappings:
            col = _find_col(df, col_candidates)
            if not col:
                continue

            skip = skip_desc if (skip_desc and col_candidates is _DESC_COLS) else ()
            for idx, row in df.iterrows():
                if idx in skip:
                    continue
                val = row.get(col)
                if pd.isna(val) or not str(val).strip():
                    continue

                original = str(val)
                if by_country:
                    land1 = row.get(country_col) if country_col else None
                    land1 = None if land1 is None or pd.isna(land1) else str(land1)
                    standardised = func(original, land1)
                else:
                    standardised = func(original)

                if standardised != original:
                    key = _record_key(row, df)
                    results.append({
                        "object_type": object_type,
                        "status": "detected",
                        "record_key": key,
                        "record_data_before": {col: original},
                        "record_data_after": {col: standardised},
                        "confidence": confidence,
                        "rule_id": None,
                        "version_id": version_id,
                        "tenant_id": tenant_id,
                        "priority": 40,
                        "merge_preview": None,
                        "category": "standardisation",
                    })

        return results

    def detect_normalisation(self, df: pd.DataFrame, object_type: str, version_id: str, tenant_id: str,
                             norm) -> list[dict]:
        """Units against the system's unit table and descriptions against the active templates. Fills
        ``norm.stats``. Works on distinct values and joins back by group code, never row by row."""
        return self._normalise(df, object_type, version_id, tenant_id, norm)[0]

    def _normalise(self, df, object_type, version_id, tenant_id, norm) -> tuple[list[dict], "set | pd.Index"]:
        keys = _record_keys(df)
        stats: dict = {"material_types": {}, "units": {}}
        out = self._unit_candidates(df, object_type, version_id, tenant_id, norm, keys, stats)
        descs, handled = self._description_candidates(df, object_type, version_id, tenant_id, norm, keys, stats)
        norm.stats.update(stats)
        return out + descs, handled

    @staticmethod
    def _cand(object_type, version_id, tenant_id, key, col, before, after, conf, rule, category) -> dict:
        # cleaning_queue.rule_id is a uuid foreign key to cleaning_rules, so the normalisation rule identity
        # (NORM_UOM, NORM_DESC:<template>:<version>) is carried in check_id; rule_id stays unset. Kept lean: a
        # run can hold a few hundred thousand of these.
        return {
            "object_type": object_type, "status": "detected", "record_key": key,
            "record_data_before": {col: before}, "record_data_after": {col: after} if after is not None else {},
            "confidence": conf, "check_id": rule, "field": col, "version_id": version_id, "tenant_id": tenant_id,
            "priority": 40, "category": category,
        }

    def _unit_candidates(self, df, object_type, version_id, tenant_id, norm, keys, stats) -> list[dict]:
        from api.services.country_normalisers import normalise_unit, same_dimension, si_factor, unit_dimension

        cols: list[str] = []
        if object_type in _UOM_TYPES:
            c = _find_col(df, _UOM_COLS)
            if c:
                cols.append(c)
        if object_type in _DESC_TYPES:
            for name in _UNIT_FIELD_COLS:
                c = _find_col(df, [name])
                if c and c not in cols:
                    cols.append(c)
        units = norm.units
        lang = norm.language
        out: list[dict] = []
        for col in cols:
            ser = df[col]
            ok = (ser.notna() & (ser.astype("string").str.strip() != "")).to_numpy()
            if not ok.any():
                continue
            vals = ser[ok].astype(str)
            res = {v: normalise_unit(v, units, lang) for v in vals.unique()}
            status = vals.map({v: r.status for v, r in res.items()})
            newv = vals.map({v: r.value for v, r in res.items()})
            role = _UNIT_ROLE.get(col.split(".")[-1].lower())
            dim = unit_dimension(units, role) if (units is not None and role) else None
            wrong = np.zeros(len(vals), dtype=bool)
            if dim:
                wrong = vals.map({v: units.dimension.get(r.value) not in (None, dim) for v, r in res.items()}).to_numpy(dtype=bool)
            pos = np.flatnonzero(ok)
            is_norm = (status == "normalised").to_numpy()
            prop = np.flatnonzero(is_norm & (newv != vals).to_numpy())
            flag = np.flatnonzero(((status == "ambiguous") | (status == "invalid")).to_numpy())
            stats["units"][col] = {
                "total": int(ok.sum()), "normalised": int(is_norm.sum()),
                "ambiguous": int((status == "ambiguous").sum()), "invalid": int((status == "invalid").sum()),
                "wrong_dimension": int(wrong.sum()), "conversion_mismatch": 0}
            for j, v, nv in zip(prop, vals.iloc[prop].tolist(), newv.iloc[prop].tolist()):
                out.append(self._cand(object_type, version_id, tenant_id, keys[pos[j]], col, v, nv, 90,
                                      "NORM_UOM", "standardisation"))
            for j, v, st in zip(flag, vals.iloc[flag].tolist(), status.iloc[flag].tolist()):
                out.append(self._cand(object_type, version_id, tenant_id, keys[pos[j]], col, v, None, 0,
                                      f"NORM_UOM:{st}", "validation"))
            for j, v in zip(np.flatnonzero(wrong), vals.iloc[np.flatnonzero(wrong)].tolist()):
                out.append(self._cand(object_type, version_id, tenant_id, keys[pos[j]], col, v, None, 0,
                                      "NORM_UOM:wrong_dimension", "validation"))
        # alternative unit conversions against the SI factors of the unit table
        cm = {n: _find_col(df, [n]) for n in ("meins", "meinh", "umrez", "umren")}
        if units is not None and all(cm.values()) and object_type in _DESC_TYPES:
            from decimal import Decimal, InvalidOperation
            sub = pd.DataFrame({n: _text(df[c]) for n, c in cm.items()})
            codes, first = _groups(sub)
            bad = np.zeros(len(first), dtype=bool)
            for u, r in enumerate(sub.iloc[first].itertuples(index=False)):
                try:
                    base = normalise_unit(r.meins, units, norm.language).value
                    alt = normalise_unit(r.meinh, units, norm.language).value
                    ratio = Decimal(r.umrez.rstrip("-")) / Decimal(r.umren.rstrip("-"))
                except (InvalidOperation, ZeroDivisionError):
                    continue
                if base == alt or not same_dimension(units, base, alt):
                    continue
                fb, fa = si_factor(units, base), si_factor(units, alt)
                if not fb or not fa:
                    continue
                expect = fa / fb
                tol = Decimal(5) / (Decimal(10) ** (max(units.decimals.get(alt, 0), 3) + 1))
                bad[u] = abs(ratio - expect) > tol * max(expect, ratio)
            sel = np.flatnonzero(bad[codes])
            stats["units"][cm["meinh"]] = {**stats["units"].get(cm["meinh"], {}), "conversion_mismatch": int(len(sel))}
            for i in sel:
                row = sub.iloc[i]
                out.append(self._cand(object_type, version_id, tenant_id, keys[i], cm["umrez"],
                                      f"{row.umrez}/{row.umren}", None, 0, "NORM_UOM:conversion_mismatch", "validation"))
        return out

    def _description_candidates(self, df, object_type, version_id, tenant_id, norm, keys, stats) -> tuple[list[dict], "set | pd.Index"]:
        from api.services.normalisation import template_for

        dcol = _find_col(df, _DESC_COLS) if object_type in _DESC_TYPES else None
        if not dcol or not norm.templates:
            return [], set()
        ser = df[dcol]
        ok = (ser.notna() & (ser.astype("string").str.strip() != "")).to_numpy()
        if not ok.any():
            return [], set()
        mtc, mgc, lgc = _find_col(df, _MTART_COLS), _find_col(df, _MATERIAL_GROUP_COLS), _find_col(df, _LANG_COLS)
        sub = pd.DataFrame({"d": _text(ser)[ok]})
        sub["mt"] = _text(df[mtc])[ok] if mtc else ""
        sub["mg"] = _text(df[mgc])[ok] if mgc else ""
        sub["lg"] = _text(df[lgc])[ok].str.upper() if lgc else norm.language
        src_cols: dict = {}
        for src, names in _ATTR_COLS.items():
            c = _find_col(df, names)
            if c:
                src_cols[src] = f"a{len(src_cols)}"
                sub[src_cols[src]] = _text(df[c])[ok]
        codes, first = _groups(sub)
        counts = np.bincount(codes)
        results: list = []
        for u, r in enumerate(sub.iloc[first].to_dict("records")):
            lang = r["lg"] or norm.language
            tpl = template_for(norm.templates, r["mt"], r["mg"] or None, lang)
            if tpl is None:
                results.append(None)
                continue
            body = tpl.get("body") or {}
            terms = norm.terms.get(f"{lang}|{r['mt']}") or norm.terms.get(lang) or Terms({}, {}, frozenset(), frozenset())
            attrs = {src: r[c] for src, c in src_cols.items() if r[c]}
            if r["mg"] and (norm.group_text.get(lang) or {}).get(r["mg"]):
                attrs["T023T.WGBEZ"] = norm.group_text[lang][r["mg"]]
            parsed = parse_description(r["d"], body, terms, norm.units)
            results.append((tpl, render_description(body, attrs, parsed, terms, int(body.get("max_len") or 40))))
        mts = stats["material_types"]
        for u, res in enumerate(results):
            r = sub.iloc[first[u]]
            n = int(counts[u])
            m = mts.setdefault(r["mt"], {"total": 0, "conforming": 0, "proposals": 0, "too_long": 0, "no_template": 0,
                                         "unknown": {}})
            m["total"] += n
            if res is None:
                m["no_template"] += n
                continue
            rr = res[1]
            m["conforming"] += n if rr.status == "conforms" else 0
            m["proposals"] += n if rr.status in ("normalised", "reordered", "shortened") else 0
            m["too_long"] += n if rr.status in ("too_long", "no_noun") else 0
            for t in rr.unknown:
                m["unknown"][t] = m["unknown"].get(t, 0) + n
        for m in mts.values():
            m["unknown"] = dict(sorted(m["unknown"].items(), key=lambda kv: -kv[1])[:20])

        handled_codes = np.array([r is not None for r in results])
        pos = np.flatnonzero(ok)
        handled = df.index[pos[handled_codes[codes]]]
        need = np.array([r is not None and r[1].status != "conforms" for r in results])
        out: list[dict] = []
        conf = {"normalised": 90, "reordered": 75, "shortened": 60}
        for i in np.flatnonzero(need[codes]):
            tpl, rr = results[codes[i]]
            orig = sub["d"].iloc[i]
            rule = f"NORM_DESC:{tpl['id']}:{tpl['version']}"
            if rr.text is None:
                out.append(self._cand(object_type, version_id, tenant_id, keys[pos[i]], dcol, orig, None, 0,
                                      rule, "validation"))
            elif rr.text != orig:
                out.append(self._cand(object_type, version_id, tenant_id, keys[pos[i]], dcol, orig, rr.text,
                                      conf.get(rr.status, 60), rule, "standardisation"))
        return out, handled

    def detect_enrichment_gaps(
        self,
        df: pd.DataFrame,
        object_type: str,
        version_id: str,
        tenant_id: str,
    ) -> list[dict]:
        """Category 3: Flag missing fields that should be populated."""
        results: list[dict] = []

        # Define checks per object type: (column_candidates, confidence, default_value_or_None)
        checks: list[tuple[list[str], int, str | None]] = []

        if object_type in ("business_partner", "customer", "vendor"):
            checks = [
                (_PAYMENT_COLS, 80, None),
                (_CURRENCY_COLS, 90, "ZAR"),
                (_COUNTRY_COLS, 85, "ZA"),
            ]
        elif object_type == "material":
            checks = [
                (_BASE_UNIT_COLS, 95, None),
                (_MATERIAL_GROUP_COLS, 70, None),
            ]
        # ECC Finance
        elif object_type == "fi_gl":
            checks = [
                (_CURRENCY_COLS, 90, "ZAR"),
                (_DESC_COLS, 60, None),
            ]
        elif object_type in ("accounts_payable", "accounts_receivable"):
            checks = [
                (_PAYMENT_COLS, 80, None),
                (_CURRENCY_COLS, 90, "ZAR"),
                (_COUNTRY_COLS, 85, "ZA"),
                (_EMAIL_COLS, 70, None),
            ]
        # ECC Operations
        elif object_type in ("plant_maintenance", "asset_accounting"):
            checks = [(_DESC_COLS, 70, None)]
        elif object_type in ("production_planning", "mm_purchasing"):
            checks = [(_UOM_COLS, 85, None)]
        elif object_type == "sd_customer_master":
            checks = [
                (_PAYMENT_COLS, 80, None),
                (_COUNTRY_COLS, 85, "ZA"),
            ]
        elif object_type == "sd_sales_orders":
            checks = [(_UOM_COLS, 80, None)]
        # SuccessFactors
        elif object_type == "employee_central":
            checks = [
                (_EMAIL_COLS, 80, None),
                (_PHONE_COLS, 70, None),
                (_COUNTRY_COLS, 85, "ZA"),
            ]
        elif object_type in ("compensation", "payroll_integration"):
            checks = [(_CURRENCY_COLS, 95, "ZAR")]
        elif object_type == "benefits":
            checks = [(_ACTIVITY_COLS, 70, None)]
        elif object_type == "recruiting_onboarding":
            checks = [
                (_EMAIL_COLS, 85, None),
                (_PHONE_COLS, 70, None),
            ]
        elif object_type == "time_attendance":
            checks = [(_STATUS_COLS, 75, None)]
        # Warehouse
        elif object_type in ("ewms_stock", "ewms_transfer_orders"):
            checks = [(_UOM_COLS, 85, None)]
        elif object_type == "batch_management":
            checks = [(_ACTIVITY_COLS, 80, None)]
        elif object_type == "fleet_management":
            checks = [(_ACTIVITY_COLS, 75, None), (_DESC_COLS, 60, None)]
        elif object_type == "transport_management":
            checks = [(_COUNTRY_COLS, 85, None)]
        # Catch-all for remaining modules
        else:
            checks = [
                (_COUNTRY_COLS, 85, "ZA"),
                (_CURRENCY_COLS, 90, "ZAR"),
                (_DESC_COLS, 50, None),
            ]

        for col_candidates, confidence, default_value in checks:
            col = _find_col(df, col_candidates)
            if not col:
                continue

            for idx, row in df.iterrows():
                val = row.get(col)
                if pd.isna(val) or str(val).strip() == "":
                    key = _record_key(row, df)
                    after = {col: default_value} if default_value else {}
                    results.append({
                        "object_type": object_type,
                        "status": "detected",
                        "record_key": key,
                        "record_data_before": {col: None},
                        "record_data_after": after,
                        "confidence": confidence,
                        "rule_id": None,
                        "version_id": version_id,
                        "tenant_id": tenant_id,
                        "priority": 30,
                        "merge_preview": None,
                        "category": "enrichment",
                    })

        return results

    def detect_validation_errors(
        self,
        df: pd.DataFrame,
        object_type: str,
        version_id: str,
        tenant_id: str,
    ) -> list[dict]:
        """Category 4: SA-specific validation checks."""
        results: list[dict] = []

        # SA ID validation
        id_col = _find_col(df, _ID_COLS)
        if id_col:
            for idx, row in df.iterrows():
                val = row.get(id_col)
                if pd.isna(val) or not str(val).strip():
                    continue
                check = validate_sa_id(str(val).strip())
                if not check["valid"]:
                    key = _record_key(row, df)
                    results.append({
                        "object_type": object_type,
                        "status": "detected",
                        "record_key": key,
                        "record_data_before": {id_col: str(val), "error": check["error"]},
                        "record_data_after": {},
                        "confidence": 95,
                        "rule_id": None,
                        "version_id": version_id,
                        "tenant_id": tenant_id,
                        "priority": 60,
                        "merge_preview": None,
                        "category": "validation",
                    })

        country_col = _find_col(df, _COUNTRY_COLS)

        # SA VAT validation (10 digits starting with 4)
        vat_col = _find_col(df, _VAT_COLS)
        if vat_col:
            for idx, row in df.iterrows():
                val = row.get(vat_col)
                if pd.isna(val) or not str(val).strip():
                    continue
                vat_str = str(val).strip()
                import re
                if _row_land1(row, country_col) not in (None, "ZA"):
                    continue  # non-SA VAT is validated by the country-aware check below
                if not re.match(r"^4\d{9}$", vat_str):
                    key = _record_key(row, df)
                    results.append({
                        "object_type": object_type,
                        "status": "detected",
                        "record_key": key,
                        "record_data_before": {vat_col: vat_str, "error": "must be 10 digits starting with 4"},
                        "record_data_after": {},
                        "confidence": 90,
                        "rule_id": None,
                        "version_id": version_id,
                        "tenant_id": tenant_id,
                        "priority": 55,
                        "merge_preview": None,
                        "category": "validation",
                    })

        # Country-aware phone / postcode / VAT: flag only status "invalid"
        # (unknown country is not an error, the rule just does not exist for it).
        if country_col:
            for cols, fn, field in (
                (_PHONE_COLS, normalise_phone, "phone"),
                (_POSTCODE_COLS, normalise_postcode, "postcode"),
                (_VAT_COLS, normalise_tax_number, "VAT number"),
            ):
                col = _find_col(df, cols)
                if not col:
                    continue
                for idx, row in df.iterrows():
                    val = row.get(col)
                    land1 = _row_land1(row, country_col)
                    if pd.isna(val) or not str(val).strip() or not land1:
                        continue
                    if land1 == "ZA" and fn is normalise_tax_number:
                        continue  # already covered by the SA VAT check above
                    if fn(str(val), land1).status != "invalid":
                        continue
                    results.append({
                        "object_type": object_type,
                        "status": "detected",
                        "record_key": _record_key(row, df),
                        "record_data_before": {col: str(val), "error": f"invalid {field} for country {land1}"},
                        "record_data_after": {},
                        "confidence": 85,
                        "rule_id": None,
                        "version_id": version_id,
                        "tenant_id": tenant_id,
                        "priority": 50,
                        "merge_preview": None,
                        "category": "validation",
                    })

        # Bank branch validation
        branch_col = _find_col(df, _BRANCH_COLS)
        if branch_col:
            for idx, row in df.iterrows():
                val = row.get(branch_col)
                if pd.isna(val) or not str(val).strip():
                    continue
                check = validate_sa_bank_branch(str(val).strip())
                if not check["valid"]:
                    key = _record_key(row, df)
                    results.append({
                        "object_type": object_type,
                        "status": "detected",
                        "record_key": key,
                        "record_data_before": {branch_col: str(val)},
                        "record_data_after": {},
                        "confidence": 85,
                        "rule_id": None,
                        "version_id": version_id,
                        "tenant_id": tenant_id,
                        "priority": 45,
                        "merge_preview": None,
                        "category": "validation",
                    })

        # Numeric validation — zero/negative stock quantities, zero prices on active materials
        stock_col = _find_col(df, _STOCK_COLS)
        if stock_col:
            for idx, row in df.iterrows():
                val = row.get(stock_col)
                if pd.isna(val):
                    continue
                try:
                    num = float(val)
                    if num <= 0:
                        key = _record_key(row, df)
                        results.append({
                            "object_type": object_type,
                            "status": "detected",
                            "record_key": key,
                            "record_data_before": {stock_col: str(val), "issue": "zero or negative stock"},
                            "record_data_after": {},
                            "confidence": 80,
                            "rule_id": None,
                            "version_id": version_id,
                            "tenant_id": tenant_id,
                            "priority": 40,
                            "merge_preview": None,
                            "category": "validation",
                        })
                except (ValueError, TypeError):
                    pass

        # Currency code validation — applies to all modules with a currency field
        currency_col = _find_col(df, _CURRENCY_COLS)
        if currency_col:
            valid_currencies = {"ZAR", "USD", "EUR", "GBP", "AUD", "CAD", "CHF", "JPY", "CNY",
                                "BWP", "NAD", "ZMW", "KES", "NGN", "MZN", "INR", "BRL"}
            for idx, row in df.iterrows():
                val = row.get(currency_col)
                if pd.isna(val) or not str(val).strip():
                    continue
                currency_str = str(val).strip().upper()
                if currency_str not in valid_currencies:
                    key = _record_key(row, df)
                    results.append({
                        "object_type": object_type,
                        "status": "detected",
                        "record_key": key,
                        "record_data_before": {currency_col: currency_str, "error": "unknown currency code"},
                        "record_data_after": {},
                        "confidence": 85,
                        "rule_id": None,
                        "version_id": version_id,
                        "tenant_id": tenant_id,
                        "priority": 50,
                        "merge_preview": None,
                        "category": "validation",
                    })

        # Negative amount validation — runs for any module with an amount column
        amount_col = _find_col(df, _AMOUNT_COLS)
        if amount_col:
            for idx, row in df.iterrows():
                val = row.get(amount_col)
                if pd.isna(val):
                    continue
                try:
                    num = float(val)
                    if num < 0:
                        key = _record_key(row, df)
                        results.append({
                            "object_type": object_type,
                            "status": "detected",
                            "record_key": key,
                            "record_data_before": {amount_col: str(val), "issue": "negative amount"},
                            "record_data_after": {},
                            "confidence": 80,
                            "rule_id": None,
                            "version_id": version_id,
                            "tenant_id": tenant_id,
                            "priority": 45,
                            "merge_preview": None,
                            "category": "validation",
                        })
                except (ValueError, TypeError):
                    pass

        price_col = _find_col(df, _PRICE_COLS)
        if price_col and object_type == "material":
            status_col = _find_col(df, _STATUS_COLS)
            for idx, row in df.iterrows():
                val = row.get(price_col)
                if pd.isna(val):
                    continue
                try:
                    num = float(val)
                    if num == 0:
                        # Check if material is active (no block status)
                        is_active = True
                        if status_col:
                            s = row.get(status_col)
                            if pd.notna(s) and str(s).strip().lower() in ("blocked", "x", "1"):
                                is_active = False
                        if is_active:
                            key = _record_key(row, df)
                            results.append({
                                "object_type": object_type,
                                "status": "detected",
                                "record_key": key,
                                "record_data_before": {price_col: str(val), "issue": "zero price on active material"},
                                "record_data_after": {},
                                "confidence": 80,
                                "rule_id": None,
                                "version_id": version_id,
                                "tenant_id": tenant_id,
                                "priority": 40,
                                "merge_preview": None,
                                "category": "validation",
                            })
                except (ValueError, TypeError):
                    pass

        return results

    def detect_lifecycle_issues(
        self,
        df: pd.DataFrame,
        object_type: str,
        version_id: str,
        tenant_id: str,
    ) -> list[dict]:
        """Category 5: Activity-based lifecycle issues."""
        results: list[dict] = []
        now = datetime.now(timezone.utc)

        # Dormant records — last activity > 24 months ago
        activity_col = _find_col(df, _ACTIVITY_COLS)
        if activity_col:
            for idx, row in df.iterrows():
                val = row.get(activity_col)
                if pd.isna(val):
                    continue
                try:
                    dt = pd.to_datetime(val, utc=True)
                    months_ago = (now - dt).days / 30.44
                    if months_ago > 24:
                        key = _record_key(row, df)
                        results.append({
                            "object_type": object_type,
                            "status": "detected",
                            "record_key": key,
                            "record_data_before": {activity_col: str(val), "issue": "dormant", "months_inactive": round(months_ago)},
                            "record_data_after": {"suggested_action": "review for block"},
                            "confidence": 70,
                            "rule_id": None,
                            "version_id": version_id,
                            "tenant_id": tenant_id,
                            "priority": 20,
                            "merge_preview": None,
                            "category": "lifecycle",
                        })
                except Exception:
                    pass

        # Archival candidates — status=blocked > 12 months
        status_col = _find_col(df, _STATUS_COLS)
        if status_col and activity_col:
            for idx, row in df.iterrows():
                s = row.get(status_col)
                if pd.isna(s) or str(s).strip().lower() not in ("blocked", "x", "1"):
                    continue
                val = row.get(activity_col)
                if pd.isna(val):
                    continue
                try:
                    dt = pd.to_datetime(val, utc=True)
                    months_ago = (now - dt).days / 30.44
                    if months_ago > 12:
                        key = _record_key(row, df)
                        results.append({
                            "object_type": object_type,
                            "status": "detected",
                            "record_key": key,
                            "record_data_before": {status_col: str(s), activity_col: str(val), "issue": "archival candidate"},
                            "record_data_after": {"suggested_action": "archive"},
                            "confidence": 65,
                            "rule_id": None,
                            "version_id": version_id,
                            "tenant_id": tenant_id,
                            "priority": 15,
                            "merge_preview": None,
                            "category": "lifecycle",
                        })
                except Exception:
                    pass

        # Access risk — terminated employees with active status
        if object_type in ("employee", "employee_central"):
            term_col = _find_col(df, _TERMINATION_COLS)
            emp_status_col = _find_col(df, _STATUS_COLS)
            if term_col and emp_status_col:
                for idx, row in df.iterrows():
                    term_val = row.get(term_col)
                    status_val = row.get(emp_status_col)
                    if pd.isna(term_val) or pd.isna(status_val):
                        continue
                    try:
                        term_dt = pd.to_datetime(term_val, utc=True)
                        if term_dt < now and str(status_val).strip().upper() == "A":
                            key = _record_key(row, df)
                            results.append({
                                "object_type": object_type,
                                "status": "detected",
                                "record_key": key,
                                "record_data_before": {
                                    term_col: str(term_val),
                                    emp_status_col: str(status_val),
                                    "issue": "access risk — terminated but active",
                                },
                                "record_data_after": {emp_status_col: "I", "suggested_action": "deactivate"},
                                "confidence": 95,
                                "rule_id": None,
                                "version_id": version_id,
                                "tenant_id": tenant_id,
                                "priority": 90,
                                "merge_preview": None,
                                "category": "lifecycle",
                            })
                    except Exception:
                        pass

        return results
