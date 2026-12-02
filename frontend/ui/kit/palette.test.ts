import { readFileSync } from "node:fs";
import { join } from "node:path";
import { describe, expect, it } from "vitest";

const css = readFileSync(join(__dirname, "kit.css"), "utf8");
const mdm = readFileSync(join(__dirname, "..", "screens", "mdm", "Mdm.tsx"), "utf8");

describe("on-palette colour", () => {
  it("source and target bars use the data colour and a neutral, not magenta or teal", () => {
    expect(css).toMatch(/data-k="actual"\] \{ background: var\(--mx-data\); \}/);
    expect(css).toMatch(/data-k="projected"\] \{ background: var\(--mx-chart-5\); \}/);
  });

  it("the environment badge is neutral and only its dot carries the tone", () => {
    expect(css).not.toMatch(/\.mx-env\[data-env="prod"\] \{ color/);
    expect(css).toMatch(/\.mx-env\[data-env="prod"\]::before \{ background: var\(--mx-bad\); \}/);
    expect(css).not.toMatch(/\.mx-topbar\[data-prod\] \{ border/);
  });

  it("MDM tiles carry no decorative bars", () => {
    expect(mdm).not.toMatch(/StatTile[^>]*\bbar=/);
  });
});
