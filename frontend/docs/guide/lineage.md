# Lineage

Lineage draws why a failing value matters: from the source table, to the field, to the rule that fails on it, to the S/4 feature it blocks or degrades. The **Lineage** tab of an object draws it for the failing rules with the highest value at risk. Open it from the object's tabs, for example `/o/ecc-production/material-master/lineage`.

## What is on it

- **Four columns**: **Source tables** (`MARA`, `MARC`, `MBEW`), **Fields** (`MARA-MEINS`), **Rules** (`MM142`) and **S/4 features** (Migration cockpit: material load, Material ledger actual costing, Embedded EWM product master and so on).
- **Node facts**: "Hover or focus a node to see its facts here. Click a rule or a feature to open it." Click a node to pin its facts; under them **Upstream** lists the nodes that feed it and **Downstream** the nodes it feeds, each with a count, or "None". Select one to move the facts to it.
- **Export as SVG**: the drawing as a file for a slide or a document.
- The line under it: "Drawn from the 8 failing rules of Material master with the highest value at risk. Features come from the impact model of the current run."

## Related objects

The object header lists the related objects with their relation, **upstream** or **downstream**. An upstream object's failures pass into this one, so the Work ledger and the record inspector say which to fix first, for example "Fix Material master first: 3,640 upstream failures. Records there fail before this object can pass."

## The numbers and where they come from

- The rules drawn are the failing rules of this object in the current run, highest value at risk first.
- The features and whether each is blocked or degraded come from the feature impact rules of the run: the same mapping the Readiness tab shows.

## Field lineage

Below the drawing, **Field lineage** lists every field the object extracts, table by table: the business term (the glossary term when one is defined, otherwise the SAP dictionary text), the check table the field points to, and who owns that check table. An owner of *Configuration* means customizing; an object as owner means master data that has to load first. The rule count shows how many rules read the field, with links to the first rules. Filter by table, field or term. A field the dictionary does not know is marked, never guessed.

## Field usage

The tab **Field usage** (and the card on the object's Lineage tab) says which steps write and read each field of an object. States: **Used**, **Written, not read**, **Filled, never changed** and **Unused**. A field can be **Proposed for exclusion**: open it, write a note and **Approve exclusion**, or **Keep the field**. An approved exclusion is recorded and shown; it does not switch a rule off or change a load. Without evidence for the system the tab says so and links to the Processes screen to read it.

## What you can do, by role

- **Everyone**: read, open a rule or a feature, export as SVG.

## Keyboard

- `Tab` moves through the nodes; the node facts follow the focus. `Enter` opens a rule or a feature.

## When something is wrong

- **The drawing is empty**: no rule of this object fails in the current run, or the object has no run.
- **A feature you expect is missing**: no impact rule maps the failing rules to it. Impact rules are shipped with Meridian; ask your administrator.
