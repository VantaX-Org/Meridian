# Golden records

A golden record is the one trusted version of a thing your systems hold more than once, such as a material kept twice or a supplier in two systems. The **Golden records** tab of an object lists the match candidates waiting for review, the golden records already built and the survivorship rules that decide, field by field, which value survives. Open it from the object's tabs, for example `/o/ecc-production/material-master/golden`.

## What is on it

- **Match candidates**: "148 pairs to review", best score first, each pair with its match score and both keys, for example "0.94, MATNR=5000 and MATNR=6000", and **Review**. "Showing the first 5 of 148, best score first." **Show 20 more** loads more. With the approve permission each pair has a box: tick the pairs a steward should decide, pick a priority (Urgent, Normal or Low) and, if you like, a due date, then **Send N to a steward**. The pairs go on the stewardship queue as merge decisions, due in 48 hours unless you set a date.
- **Golden records**: "1,284 records", with golden key, name, sources, survivorship, confidence, last merged and open conflicts. The line under the table explains them: "Confidence is the match engine's score for the surviving record. Last merged is when the record last changed. Open conflicts are fields where the sources disagree and no rule has settled it."
- **Survivorship rules**: the rule per field, for example "MARA-MEINS Trusted source, ECC production" or "MARA-MATKL Most recent", with **Edit the rules**.

## The golden record inspector

Open a golden record for **Golden fields and how each value was chosen** (the value chosen, the rule that chose it, or "No rule decided this field"), its **Source records**, its open conflicts and its history ("No merge has changed this record yet."). **Choose records to split out** separates a record merged in by mistake.

## Review a pair

**Review** opens the pair: Record A and Record B **Side by side**, "The two records side by side, pick a value per field", with the **Fields that differ** and **Keep the key of** to choose the surviving key. "Each value you pick on a field that differs is kept in the merged record; the others follow the survivor." **Reason for your decision** is filled in already from the match evidence, for example "Same name, tax number (94% match)": "Suggested from the match evidence. Edit it if needed. It is kept in the audit trail." Then:

- **Merge these records** keeps the surviving record and folds the other into it. A preview shows **After the merge** before you confirm.
- **Not a duplicate** asks you to confirm in **Keep both records**: "These are different records. Keep both and stop proposing this pair." Afterwards: "Kept apart. A and B stay separate records and are not proposed as duplicates again."

Deciding on duplicates needs the approve permission. The same pairs show on an object's cleaning queue under **Duplicates**, and on a record's page as **Duplicates of this record**. Every decision is in the audit log.

## Survivorship rules

"A rule decides which record's value survives in the golden record, field by field. A field with no rule keeps the survivor's value. Rules are listed by field." The rule types and what each says:

- **Most recent**: "The value from the record changed last survives."
- **Most complete**: "The longest non-empty value survives."
- **Most frequent**: the value most sources hold survives.
- **Trusted source**: "The value from the first trusted system that has one survives." List the trusted systems in priority order.
- **Chain of systems** and **Manual override**.

Each rule has a weight from 0 to 100 and can be switched off. A rule the miner suggested is marked "suggested by the miner" and takes effect only when a person saves it. **Save rules** stores them; they apply at the next match run.

### Preview before you save

**Preview** runs the rules on the screen over the stored match clusters, with the same survivorship logic a merge uses, and compares the result with the golden values stored now. Nothing is saved. It shows how many golden records and values would change, each changed attribute with its dictionary text and check table, and sample changes with the value before, the value after and the winning record. Each new value is checked against the SAP data dictionary: length, fixed values of the domain, and the check table (your configuration snapshot first, the SAP standard baseline second). When the value set of a check table is not known, the check is shown as not run, never guessed. The preview reads at most 500 clusters and says so when there are more. Anyone with read access to master data can run it.

## The numbers and where they come from

- **Match score** and **Confidence** come from the deterministic match engine, from 0 to 1 and as a percentage.
- **Sources** counts the records merged into the golden record.
- **Open conflicts** counts fields where the sources disagree and no rule settled it.

## What you can do, by role

- **Data owner** (approve): merge a pair or mark it not a duplicate. "Merging, or marking a pair as not a duplicate, needs the approve permission. A data owner can decide this pair."
- **Data steward** (mdm create and edit): read pairs, edit survivorship rules.
- **Everyone else**: read, export.

## Keyboard

- `j` and `k` move through candidates and golden records, `Enter` opens.
- `Esc` closes the inspector.

## When something is wrong

- **No match candidates**: matching has not run for this object, or found nothing above its threshold.
- **Many open conflicts**: a field without a survivorship rule. Add one for the fields downstream processes depend on.
- **A golden value differs from SAP**: golden records live in Meridian. SAP changes only through an approved batch or an approved write-back.
