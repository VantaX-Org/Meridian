import { describe, expect, it } from "vitest";
import { readFileSync } from "node:fs";

/** Delete and Remove on these screens sit in the row or page overflow menu, toned bad, behind a confirm. */
const screens = [
  "ui/screens/systems/Systems.tsx",
  "ui/screens/admin/Reports.tsx",
  "ui/screens/load/Maps.tsx",
  "ui/screens/runs/Run.tsx",
  "ui/screens/load/MigrationRun.tsx",
  "ui/screens/load/Pairs.tsx",
  "ui/screens/systems/ExtractionsTab.tsx",
  "ui/screens/admin/access/Webhooks.tsx",
  "ui/screens/admin/access/ApiKeys.tsx",
  "ui/screens/admin/access/Notify.tsx",
  "ui/screens/people/Digests.tsx",
];

describe("destructive actions live in the overflow menu", () => {
  it.each(screens)("%s has no inline Delete or Remove button", (f) => {
    const s = readFileSync(f, "utf8");
    expect(s).not.toMatch(/<Button[^>]*>\{t\("(Delete|Remove)( run)?"\)\}<\/Button>/);
    expect(s).toMatch(/danger: true/);
    expect(s).toMatch(/<Confirm/);
  });
});
