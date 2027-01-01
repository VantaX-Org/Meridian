# Migration

Migration shows whether your records would load into the new system, and what to fix first. Open it from **Migration** on the rail, or press g then i. Its address is `/migration`.

## What is on it

- **The steps**: Start an analysis, Fix what would not load, Load into the target, Check the result. The current step is marked.
- **The banner**: the verdict of the latest analysis. Starting an analysis only checks your records. The page updates by itself while it runs.
- **Gaps by kind**: why records would not load, grouped by the kind of problem, such as a value that is not in the check table.
- **Quality in the source and in the target**: a fold-out that compares the quality of each object before and after.
- **All analyses**: a fold-out that lists the analyses that have run, newest first. Select a date to open that analysis.
- **For the open analysis**: Gaps by kind, then **Load files** (records without blocking gaps, shaped for the target system, as CSV files or Excel), **Post-load reconciliation** (the load files compared with the target system after the load), **Field-level gaps** and **Records**, with a switch between records that would not load and records ready to load.
- **Field map**: how each source field maps to a target table and field, with the value mappings beside it.

## The workbook from the new system

The panel **Workbook from the new system** fills the new system's own workbook or load file from a finished run. It has three steps: choose the run and workbook, check what fits, export the data.

1. Choose a finished run, and the file the new system gave you. Excel (.xlsx, .xlsm, .xls, .xlsb), OpenDocument (.ods), Migration Cockpit XML (.xml), delimited text (.csv, .tsv, .txt, .dat) and ZIP files can be read.
2. Select **Check the workbook**. The check reads the workbook and exports nothing yet. The workbook itself is not kept. The one thing the check can change is the extraction, as step 5 explains.
3. Read the result: how many rows are ready and how many are held back, and how many sheets can be filled. A line under the result says which format the file was read as. A table lists each sheet with what it is filled from, the columns filled, the rows ready and the rows held back.
4. Where required columns have no data in the run, the panel names them: the new system will refuse those rows until the columns are filled. Fold-outs list the required columns with no data, the country-specific columns that were not checked, and a sample of the rows held back with the reason for each.
5. Where the workbook asks for columns the extraction does not fetch yet, Meridian adds them to the extraction of that source system, so the next run fetches them. This applies to SuccessFactors workbooks, and only to columns that name a plain property of the sheet's entity. The extraction checks each one against the source system's own metadata, so a column is learned, never invented. The panel says how many columns were added, and the fold-out **Columns added to the extraction** lists them.
6. To fetch the added columns now, select **Update the run**. It starts a new extraction and analysis of that system. When the new run finishes, choose it in step 1 and check the workbook again. Without the right to start extractions, the panel asks you to have someone who can start extractions update the run.
7. Choose **What to load**. **Everything** holds every record and its full history; use it for the first load. **Only changes since** holds only the rows changed on or after a date; use it for a top-up load. The date is prefilled with the last load date. Then export the data in the same format, as Excel or as CSV files. The export holds the ready rows in the workbook's own columns, and held rows on a Held back tab. In the same format, held rows travel in a separate file, and .xls, .xlsb, .xlsm and .ods files come back as .xlsx. Every export is recorded in the audit log. The workbook itself is not stored.

Without a finished run, the panel says so; a finished run is needed before the workbook can be filled.

## The template library

The panel **Template library** keeps the new system's load templates for each object, so the same template is filled from every run without uploading it again. It works for every object, not only SuccessFactors.

1. Choose the object. The list shows each kept template with its version, how many of its columns resolve to a field, and when it was last filled.
2. To keep a template, give it a name, choose the file (a Migration Cockpit workbook, a SuccessFactors import file, or any .xlsx or .csv) and select **Keep the template**. Uploading the same name again keeps a new version, and the column corrections of the previous version are carried over.
3. Where a column does not resolve, select **Map columns** and choose the field that column holds. Only fields of the object's own tables are offered, and a column left open is reported as absent. The column map is saved for your organisation.
4. **Check** fills the template from the latest finished run without exporting, and says how many rows are ready, how many are held back and how many approved cleansing values it applied.
5. Choose **What to load**: **Everything** or **Only changes since** a date, prefilled with the last load date. The line under it says what the files hold, for example "The filled files hold only the rows changed since 1 Nov 2026." **Download** offers **The kept file** (as it was uploaded), **Filled template** (with the current fields) and **Filled as CSV files** (one file per sheet, in a zip). The filled template is the latest run's data. Approved cleansing (batches that are approved, awaiting load or exported) is applied first. Rows that fail a check go to a Held back sheet with the reason.
6. **Download a blank template** gives a workbook with one sheet per table and a Field List sheet. The Field List names every field the object's rules read, with its description, whether it is required, its check table and its allowed values. Fields come from the data dictionary, so no field is invented.
7. **Original** downloads the file as it was uploaded.

Uploading and mapping need the right to analyse. The downloads and the check need the right to export.

## A source that is not SAP

The card **Bring in a source that is not SAP** reads an HR or payroll export, a workbook or a SQLite database and checks it against a SuccessFactors destination before anything moves.

1. Choose the file (CSV, TSV, Excel, OpenDocument or SQLite, up to 25 MB). It is read, not kept.
2. Check the profile Meridian proposes: the header row (title lines above it are skipped), the delimiter, the encoding, the date format and which columns hold dates, and whether numbers use a decimal comma. When day-first and month-first both fit every date, a **Check the date format** note asks you to pick.
3. Under **Which column is which**, give each column the pack's name for it, for example your "Emp No" is `employee_id`. The **generic_hr_csv** pack names neutral columns; a column your export does not have stays blank and the collection template asks for it.
4. Choose the mapping pack and the destination and select **Dry run**. The records are built as the load would send them and checked against the destination's own metadata and the rules generated from it. **Clean** means no record would be refused; otherwise the result lists the records per object and why. Nothing is sent to the destination.

A database server is read through a registered database connection (read-only session, checked address, row cap); its dry run is `POST /api/v1/migration/source-profiles/connections/{id}/dry-run` and needs the right to manage systems.

The card **Mapping packs** shows each pack as JSON. **Check the names** checks every name the saved pack uses against the destination's cached metadata. **Save as a new version** keeps the edit as the next version, with the reason you give; it needs the right to manage rules.

## Clean SuccessFactors data in Excel and load it back

Use this when the people who know the data would rather fix it in a spreadsheet than record by record. The file goes out, comes back cleaned, and Meridian shows you whether the score improved.

1. Open the SuccessFactors system and the object you want to clean (for example Employee Central), and choose the finished run to start from.
2. Select **Download** to save the file. It holds the data as the system holds it today, in the layout of the SuccessFactors import file, with the failing cells marked.
3. Open the file in Excel and fix the marked cells. Do not rename sheets, and do not change or delete the key columns, because they tie each row back to its record.
4. Save the file, return to the same system and object, and select **Upload cleaned file**. It must go back to the same system it came from; a file from another system is refused with the reason.
5. Meridian checks the file and tells you how many rows it read and how many it could not match. Fix anything it lists, then upload again.
6. The upload starts a new run that scores the cleaned data against the same rules. Until it does, scores do not change.
7. When the new run finishes, open the **Before and after** panel. It shows **Score before** and **Score now**, **Findings fixed**, **Still open** and **New**.
8. If a rule still fails, download again from the new run and repeat from step 2.

The upload changes only what Meridian scores. It does not write to SuccessFactors. To change the live system, load the cleaned data through your normal SuccessFactors import and run a new extraction afterwards. Downloading and uploading need the export permission.

## Post-load reconciliation: expected and real differences

Not every difference between the load file and the target is a defect. Meridian gives each differing field a cause, read from the SAP data dictionary of the target field:

- **Leading zeros (ALPHA conversion)**: the field has the ALPHA conversion exit and the values are equal once the zeros are added or removed.
- **Upper case**: the field does not allow lower case, so the target stored the value in capitals.
- **Confirmed value mapping**: the found value is the approved target value of a value mapping.
- **Cut to the target field length**: the expected value is longer than the field and the target kept its first characters.
- **Same number, other format** and **Same date, other format**: the field is a number or date field and the values are equal once read.
- **Real difference**: anything else.

Each row of **Different in target** shows the cause with the field's type, length, case rule and conversion exit beside it. **Real differences only** hides the expected ones. The summary and the tables show how many differences are real and how many have an expected cause, and only real differences count against the load.

## Load plan

The load plan at /migration/load-plan shows the order in which the migration objects load into the target, and why. Meridian reads the data dictionary: when a field an object's rules read has a check table that another object owns, the other object loads first. A customer's company code data points at a G/L account through KNB1.AKONT, so G/L accounts load before customers.

Each dependency names the field, its check table and the dictionary text, so you can check it in SE11. A dependency is required when the target refuses the record without the field; the reason comes from the mandatory field list. Every other dependency is a reference: the record loads, but the reference stays empty or is rejected until the other object is in. When objects point at each other, the reference fields inside the cycle are deferred and loaded as a delta after both objects. A cycle of required fields alone is one step that loads together.

Each object shows the state of its latest analysed migration run. It is a no-go while that run still has critical or high gaps. Every object that needs a no-go object through a required field is blocked until that object is fixed. Prerequisites are check tables no object in the plan owns: configuration to transport, or master data from outside the plan, which must be in the target before step 1.

## Load simulation

Each analysed run shows a load simulation: how many records of each load object would load into the target and how many would fail, the way the SAP Migration Cockpit reports a simulated load. A record fails when it has a critical or high gap, or a value its check table does not hold. SAP rejects a value its check table lacks whatever its severity, so every check-table miss counts.

The failures are grouped by load object, field and kind of error into one message each, built from the data dictionary. For example: Value 'ZROH' not allowed for field MARA-MTART (check table T134), or Field MAKT-MAKTX too long: CHAR 40. Each message names the field with its dictionary text, the records it affects and up to five sample record keys. Messages with no record count are structural: a field or key the target does not have.

Configuration to transport lists every check table with values the records use but the target lacks, with the count of records for each value. Transport these entries before the load, or map the values to ones the target holds.

When no target system is connected, Meridian checks values against the SAP standard baseline. A record that fails only on such values is marked provisional, because the target may already hold them. Connect the target and analyse again to confirm. The load simulation reads the run's stored findings; it does not touch the target system. The load plan gives the order in which the objects load.

## Moving to a new SuccessFactors system: dry run and load

**Project policy.** The decisions of one move project live in its policy, not in Meridian's code: the countries whose people never load, the status codes a pilot counts as active, which move defaults apply (user accounts, duplicate addresses, manager checks, pay scale check), the stages where the source replaces values the target already holds, and the objects the source has no set for. You set the project under **Choose what moves** and edit its policy below it. A project with nothing saved follows SAP standard: every country loads, no value the target holds is replaced and no record is changed. A plan copies the policy when it is made, so a later edit changes new plans only, and one project's policy never reaches another project.

**Load order and routes.** Each step of the plan shows why it sits in its wave: after a set it must reference in the target's own metadata, after a set the mapping pack names, or, where the target says nothing, in its stage. A set the target does not take on upsert shows its route instead: the module interface SAP documents for it, a SuccessFactors import, or the archive file. Until that route is built, its records go to the archive file and are never sent.

**Dry run.** The dry run of a move checks every record and sends nothing. It runs the rules on the records the move holds, reads the target's metadata to check each entity, each field sent and each required field, checks references to picklists and foundation values against the target's values and the planned ones, and runs the Job Profile Builder checks. Each record is **Checked**, **Failed** with the reason, or **Not checked** when no check could run on its step; the run lists the checks that ran and the ones that did not. **Download errors** gives the reason per record. A dry run never calls a record validated: SuccessFactors OData has no load that checks without writing, so only a real load, into a test system first, shows that the target accepts a record.

**How the load writes.** Each call carries whole people: every record of one person, all of their history, goes in one call, at most 1,000 records. Every call names its purge type. It is incremental unless the plan lists the object for a full purge. A full purge deletes every record of the person for that object that the call does not carry, so the plan shows a warning for each object it purges in full. Incremental calls isolate each record, so one bad record does not fail the others. A retry or a resume sends only what did not load; under a full purge it resends the whole person.

## Load prediction and the evidence pack

**Load prediction.** The top of the **Load simulation** tab shows, before any load, which records the target would refuse and why. Four tiles give the records judged, the records predicted to fail, the provisional ones and the match rate of the newest comparison ("Not compared yet" until there is one). **Predicted errors** lists each cause in words, the field, the organisational unit, the records, the expected SAP message (class and number, with its text), the measured precision of the predictor and its basis: **Live configuration**, **Standard baseline** or **Learned**. Open a row to list its records; each links to its record page. **Not evaluated** lists the checks that could not run and the table that could not be read.

Message class and number are never typed in by Meridian. They appear only after a real load log has shown them, so the first mock shows "Not learned yet" and later mocks show the message. A prediction on the standard baseline, with no target connected, is provisional and does not count against readiness. An empty list on the baseline is not proof that nothing would fail: the card says how many records were judged and on what basis.

**After the mock.** Upload the load log from the mock (**Upload a load log**), or reconcile against the target. The upload previews the first rows, with personal columns masked, and fills in the column mapping you used for the same headers last time. Meridian then compares what failed with what was predicted. The two-by-two table gives predicted to fail against failed, then the match rate, precision and recall. With a log only, the records without an error are taken as loaded and the card says **Successes are inferred from the error log. Reconcile against the target for a measured rate.** Keys in the log that match no record are counted and listed, never dropped; check the key columns in the mapping. **Failures we did not predict** are grouped by message with sample records. **What was learned** lists the message mappings and the rules learned from the failures. A rule stops predicting once a loaded record carries its value; a person who may manage rules can dismiss one.

**Evidence pack.** In the **Load files** tab each file has an **Evidence** column: **Signed** with the first eight characters of its hash, **Landed and agreed**, **Landed with differences**, **Building** or **Not built** (with **Build now**). Open it to see the counts and totals per object and organisational unit, the decisions applied by kind, the rule set, the ledger position, the key fingerprint, the hash and the signature, each with a copy button. After landing, the target figures sit beside the handed-over ones and each disagreement is marked. Amounts are shown per currency or unit exactly as the load file holds them; totals of different currencies are never added. **Verify now** runs every check and shows each result. If a check fails, the sheet names it and shows nothing else as trusted. **Download** gives the zip, which can be verified off the system.

What the signature proves: that the pack was not changed after it was signed by anyone without this system's signing key. It does not prove that the key was never misused by someone who holds both the database owner role and the key-encryption key. What limits that is the fingerprint you record somewhere outside this system, the audit entry made when the pack was signed and the nightly verification. Record the fingerprint, shown under Administration, Sign-in and SCIM, Signing key. **Rotate** makes a new key; packs signed before the rotation still verify with the retired key.

## What you can do, by role

The buttons depend on the role, and a button the role cannot use is not shown:

- **Start an analysis** and **Delete** on an analysis need the right to analyse. An analysis that is queued or running cannot be deleted.
- The panels **Workbook from the new system** and the load files need the right to export. They are not shown in a shared link or while viewing as another role.
- **Update the run** and **Extract the target system** need the right to start extractions. Without it, the workbook panel asks you to have someone who can start extractions update the run.
- **Run reconciliation** needs the right to analyse, and downloading its result needs the right to export.

A role that cannot read migration analyses at all sees "Your role cannot read the migration analyses."

## System comparison

System comparison pairs a source and a target system for one object, for example ECC production and S/4HANA for the material master. Open it at /system-compare. Each pair shows three scores: the source score, the score the migration analysis projects for the target, and the score measured on the target itself. When a score is missing, the screen says why, for example that the target has no completed analysis yet.

Compare now runs a comparison in the background. It reconciles the records of every table both systems extracted: how many records are in the source and in the target, how many match, how many are missing in the target and how many exist only in the target. Records are matched on the dictionary key of the table. When the target numbers records anew, set the key fields of the pair, for example the source MATNR against the target BISMT that holds the old number. Only fields from the system's dictionary are accepted.

For every matched record each field is compared. A value that differs only by leading zeros, case or spacing, a value mapping, a date format or a number format counts as equal after that change and is shown as such. Every other difference is listed in the difference grid, which you can filter by table, kind, field and text, and export to Excel or CSV with the descriptions beside the codes. Select a record to see the source and target values side by side. Up to 100 records per table and kind are kept for review; the counts always cover all records.

The comparison also checks configuration: organisational units, value lists and check tables read from the source are looked for in the target by key, by normalised key and by description. Why the scores differ lists the rules whose pass rate moved most between source and target, each linked to the rule. Scores over time draws the three scores across comparisons.

A table that cannot be compared says why: it was not extracted from one side, the extraction did not finish or holds only part of the table, or a key field is missing.

The comparison also shows **Agreed key mapping** when a key forecast has been agreed: how many keys the agreed mapping translated before the records were matched, and for an object where it was not applied, why (too many changed keys, or the mapping file is missing). When some keys were created after the agreement, the card says "The agreed mapping is older than this data. Run the forecast again." and counts them; records still waiting for numbers from the target are counted too. The same card sits on the **Value mapping** tab of a migration run. Nothing is shown while no forecast is agreed.

## Key forecast

Before systems, company codes or plants are merged, a key forecast shows which numbers would clash. Open it from **Load**, **Key forecast** (`/load/keys`), or from the **Keys** tab of a pair of systems. **New forecast** names the merge: the source systems or the plants or company codes that go into the target, and which of material, customer, vendor and business partner to check.

- **Run forecast** compares the numbers of the stored data of both sides. Each key is one of: free in the target, the same object on both sides, a different object under one number, or the same object under another number. For a different object the reason is given in words, for example "1 of 4 identity fields equal", or "Same golden record" when the match is known. If the stored data of a side is missing, the forecast says so and does not start.
- **Collisions** lists the keys and their range state. **Decide** records the number a key gets in the target. Someone else confirms a decision.
- **Match score.** A clashing number whose two records look alike is scored with the match rules of the object. The reason then reads "Match score {score}". The summary says how many clashing numbers were not scored, because they were over the limit or because the object has no active match rules.
- **Number ranges** shows each target range with how much is issued, how much is left and, when the creation dates allow it, the months left now and after the merge. Without dates it says "No date to forecast from".
- **Mapping** shows the strategy proposed per group: keep the numbers, shift by an offset, move into an external range, new numbers from a range, or map to an existing number. Rules and decisions are confirmed by a second person. **Check mapping** lists what is still wrong. **Agree** is available only when the check passes, and the agreed mapping can be downloaded per object.
- **Segments** compares plant and company code data, and says when two plants are valued in different company codes so valuation data is not compared.

In a merge confirmation in master data, a line says when the merge maps a number in an open forecast.


## Behaviour pairing and dormant records

On **Pair**, tab **Config**, **Configuration values by behaviour** pairs codes by how they act. **Behaves the same** means the attributes agree and the score is shown; **Same name, different behaviour** flags a pair that would map wrongly by name. Open a row to see the attributes that agree and differ. When the target has no transactions yet the card says "Compared by configuration only: the target has no transactions yet." On **Maps** the column **Origin** shows **Behaviour** for a pair found this way.

On the cleaning plan the card **Dormant records** counts records nothing has touched for the agreed months: how many can be left out and how many open documents block. Leaving a record out writes nothing to SAP.

## The numbers and where they come from

Gaps by kind come from the latest analysis of your records against the target system. The workbook figures come from the finished run and the workbook you choose, and nothing is guessed.

## When something is wrong

- **The workbook could not be checked**: the page shows the reason in plain words. Check that the file is the one from the new system and try again.
- **Required columns still have no data after Update the run**: the new run must finish first. Choose the new run in step 1 and check the workbook again.
- **Rows are held back**: read the table of required columns with no data, and the reasons per row, then fix the source and run again.
- **No run has finished yet**: finish a run first. The workbook cannot be filled without one.

## Keyboard

- `g` then `i` opens Migration.
- `Esc` closes the topmost layer.
