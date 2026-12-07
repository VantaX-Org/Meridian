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
  "ui/screens/admin/ops/Schedules.tsx",
  "ui/screens/admin/ops/ExternalDb.tsx",
  "ui/screens/admin/ops/MaintenanceEditor.tsx",
  "ui/screens/mdm/catalogue/DiscoveryHealth.tsx",
  "ui/screens/admin/access/Scoring.tsx",
  "ui/screens/admin/access/Users.tsx",
  "ui/screens/people/TeamAccess.tsx",
  "ui/screens/rules/RulesViews.tsx",
];

describe("destructive actions live in the overflow menu", () => {
  it.each(screens)("%s has no inline Delete or Remove button", (f) => {
    // The Systems card menu lives in SystemCards.tsx; the confirm stays in Systems.tsx.
    const s = readFileSync(f, "utf8") + (f.endsWith("systems/Systems.tsx") ? readFileSync("ui/screens/systems/SystemCards.tsx", "utf8") : "");
    expect(s).not.toMatch(/<Button[^>]*>\{t\("(Delete|Remove)( run)?"\)\}<\/Button>/);
    // Arrow functions in onClick hold a ">", so also check the label right before the closing tag.
    expect(s).not.toMatch(/>\{t\("(Delete|Remove|Remove the pack)( run)?"\)\}<\/Button>/);
    expect(s).toMatch(/danger: true/);
    expect(s).toMatch(/<Confirm/);
  });
});
