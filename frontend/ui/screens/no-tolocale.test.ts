import { readdirSync, readFileSync, statSync } from "node:fs";
import { join } from "node:path";
import { describe, expect, it } from "vitest";

/** Enterprise elevation 4.2: screens format numbers and dates through lib/format only, so locale and zone stay consistent. */
function files(dir: string): string[] {
  return readdirSync(dir).flatMap((n) => {
    const p = join(dir, n);
    if (statSync(p).isDirectory()) return files(p);
    return /\.(ts|tsx)$/.test(n) && !/\.test\.tsx?$/.test(n) ? [p] : [];
  });
}

describe("screens", () => {
  it("never call toLocaleString, toLocaleDateString or toLocaleTimeString", () => {
    const hits = files(join(__dirname)).filter((f) => /\.toLocale(Date|Time)?String\(/.test(readFileSync(f, "utf8")));
    expect(hits).toEqual([]);
  });
});
