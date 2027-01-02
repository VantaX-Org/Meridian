# Auto-fix: deterministic cleansing proposals

A rule can carry an `auto_fix` block. For every failing record the engine
(`checks/auto_fix.py`) computes a corrected value, re-runs the rule on the
corrected record and keeps the proposal only if the record then passes.
`fix_map` and `record_fix_template` stay mandatory: they explain the fix to a
person; `auto_fix` computes it.

```yaml
- id: GL214
  field: SKB1.WAERS
  ...
  auto_fix:
    when: T001.WAERS.notna()        # optional guard, df.eval syntax; bare TABLE.FIELD is fine
    steps:                          # run in order on the rule's field value
      - op: copy
        from: T001.WAERS
    confidence: medium              # high | medium | low
```

## Ops

| op | parameters | result |
|----|------------|--------|
| `strip`, `collapse_spaces`, `upper`, `lower`, `title` | none | text clean-up |
| `pad_left` | `width`, `char` (default `0`) | `4711` to `0000004711` |
| `strip_leading_zeros` | none | `000123` to `123` |
| `regex_replace` | `pattern`, `repl` | Python `re.sub` |
| `truncate` | `width` | first `width` characters |
| `map` | `values` (`__blank__`, `__other__` allowed; `null` = no proposal) | mapped value |
| `set` | `value` | constant |
| `copy` | `from` (TABLE.FIELD of the same record) | another field's value |
| `lookup` | `table`, `match: {LOOKUP_FIELD: REC.COL}`, `value` | the reference table's `value` field for the one matching row (none or several matches: no proposal) |
| `date_format` | `to` (strftime) | parses SAP, ISO, dotted, slashed and SuccessFactors `/Date(ms)/` dates |
| `gtin_check_digit` | none | GTIN/EAN with its GS1 check digit recomputed |
| `snap_source` | none | snaps a case, spacing or leading-zero variant onto the one value of the rule's own source, read as the rule runs: the live check table or picklist, the rule's list, the domain's fixed values, or (an `exists_check` on one field) the keys the target table holds. Only for `domain_value_check`, `referential_check` and `exists_check` rules. No source loaded, or no single match: no proposal. The values are never stored in the fix |

A step that returns nothing (unmapped value, unparsable date, absent lookup)
or blanks a non-blank value stops the pipeline: no proposal. A result equal to
the current value is not a proposal either.

The legacy `fix_value` (a value or a map) is shorthand for one `set` / `map`
step with confidence `medium`. A rule has `auto_fix` or `fix_value`, never both.
An unknown op, parameter or key is a validation error
(`tests/checks/test_auto_fix_schema.py` validates every shipped rule).

## Fix drafts

`api/services/fix_derive.py` sorts every rule by what can fix it, from its type and its source
(`checks/rule_sources.generated.json`): its own fix, a fix the engine derives as the rule runs (value list, domain,
check table, pattern, equal-field copy), a fix derived from its source (`snap_source` onto the target's keys,
`date_format` to `%Y%m%d` for a DATS field), or none with a reason code (a blank needs a person, a duplicate needs a
merge, and so on). `POST /api/v1/aletheia/fix-drafts/bulk` drafts a fix for every failing rule and move check of the
latest run per object: derived candidates first, then the engine's reshaping candidates, and the model
(`llm/gate.py`, aggregate shapes only) last and only when asked. Each candidate is kept only if the rule, run again
on the fixed records, passes for at least one failing record and breaks no passing one. A move check's draft is the
registry's instruction, with no executable steps. Drafts are decided through the `fix_draft` workflow (four eyes:
whoever asked for a draft cannot decide it); an approved draft acts as the rule's `auto_fix` and reaches SAP only
through the load and its live-write gate. Coverage by object and kind: `GET /api/v1/aletheia/fix-drafts/coverage`.

## Where proposals go

- **Findings**: `record_fixes` entries with `auto_fix: true` carry
  `proposed_value`, `confidence`, `record_key`, `field` and an `UPDATE` built
  from those structured values only (never from instruction text). At most
  10,000 proposals per rule per run. Sensitive fields get no proposal.
- **Fix simulation** uses the same proposals.
- **Remediation batches** are pre-filled with verified proposals and their
  confidence. High-confidence rule proposals are flagged `auto_approvable`;
  `POST /api/v1/remediation/batches/{id}/accept-high-confidence` accepts them in
  one go. Four eyes: the batch creator cannot call it.
- **Write-back** only takes structured auto_fix proposals and builds BAPI
  parameters from table, field, key and value. Fields without a verified BAPI
  mapping are refused with an error; load them through a remediation export.

## Confidence

- `high`: mechanical and unambiguous (formatting, a flag the rule itself
  requires). Safe to bulk-accept.
- `medium`: right in almost all cases but a person should glance at it
  (copying a reference value, legacy `fix_value`).
- `low`: a starting point for the steward.

## Monitoring after a cleanup

Pin the run taken after a cleanup as the system's baseline
(`POST /api/v1/versions/{id}/baseline`). Every newer run of that system is then
compared with the baseline, rule by rule (`api/services/monitor.py`, called from
`run_checks` after the record-issue lifecycle):

- Records that fail now but passed in the baseline are regressions. The run's
  `metadata.monitor` stores the count, the regressed rules, the records resolved
  since the baseline and the drafted batch.
- Regressed records that are still open and not already in a draft, approved or
  unreconciled exported batch go into a new draft batch named
  "Regressions since baseline — <date>", created by "Meridian monitor". Its
  proposals come from the same auto_fix engine.
- Stewards get an in-app notice that links to the batch. Immediate alert
  channels get a `baseline_regression` alert, and the daily and weekly digests
  include the regressed record count.
- Four eyes still apply to a system-drafted batch: the person who accepted its
  proposals cannot approve it.

To assess and fix every day, give the system a sync profile with a daily cron
schedule: each scheduled extraction re-runs the checks and the monitor.
`GET /api/v1/remediation/monitor` returns, per system with a baseline, the
baseline and newest run side by side with the newest monitor result.
