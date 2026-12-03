import { describe, expect, it } from "vitest";
import { render } from "@testing-library/react";
import { readFileSync, readdirSync, statSync } from "node:fs";
import { join } from "node:path";
import { StatTile } from "./StatTile";
import { pct } from "@/ui/screens/load/common";
import { pc } from "@/ui/screens/insights/shared";

const files = (dir: string): string[] => readdirSync(dir).flatMap((f) => {
  const p = join(dir, f);
  return statSync(p).isDirectory() ? files(p) : p.endsWith(".tsx") && !p.includes(".test.") ? [p] : [];
});

/** One number format: a tile formats its own number, grouped below 100,000 and compact above. */
describe("StatTile number format", () => {
  it("groups and compacts a plain number", () => {
    const { container, rerender } = render(<StatTile label="Rows" value={4780} />);
    expect(container.querySelector(".mx-big")?.textContent).toBe("4,780");
    rerender(<StatTile label="Rows" value={97_100} />);
    expect(container.querySelector(".mx-big")?.textContent).toBe("97,100");
    rerender(<StatTile label="Rows" value={1_234_000} />);
    expect(container.querySelector(".mx-big")?.textContent).toBe("1.2M");
  });

  it("no screen stringifies a tile value, which would skip the grouping", () => {
    const bad = files("ui").filter((f) => /<StatTile[^>]*value=\{String\(/.test(readFileSync(f, "utf8")));
    expect(bad).toEqual([]);
  });

  it("percent helpers share one precision", () => {
    expect(pct(61.84)).toBe("62%");
    expect(pc(61.84)).toBe("62%");
    expect(pct(4.26)).toBe("4.3%");
  });
});
