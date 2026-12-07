import { readFileSync } from "node:fs";
import { join } from "node:path";
import { describe, expect, it } from "vitest";

// The Aletheia dock floats over the page. Everything that reaches the bottom
// of the viewport must stop above it, or the dock covers content.
const css = (p: string) => readFileSync(join(__dirname, "..", p), "utf8");

describe("dock clearance", () => {
  const kit = css("kit/kit.css");
  it("page column ends above the dock", () => {
    expect(kit).toMatch(/\.mx-main \{ padding-block-end: var\(--mx-dock-clear\)/);
  });
  it("sticky side panel stops above the dock", () => {
    expect(kit).toMatch(/\.mx-detail\[data-side\] \{[^}]*var\(--mx-dock-clear\)/);
  });
  it("fix rail stops above the dock", () => {
    expect(css("screens/work/fix/fix.css")).toMatch(/\.mx-fixrail \{[^}]*var\(--mx-dock-clear\)/);
  });
  it("focus and anchor jumps stop above the dock", () => {
    expect(kit).toMatch(/html:has\(\.mx-dock\) \{ scroll-padding-block-end/);
  });
});
