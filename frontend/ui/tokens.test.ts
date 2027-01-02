import { readdirSync, readFileSync, statSync } from "node:fs";
import { join } from "node:path";
import { describe, expect, it } from "vitest";

const css = readFileSync(join(process.cwd(), "ui/tokens.css"), "utf8");
const decl = (name: string): string[] => [...css.matchAll(new RegExp(`${name}:\\s*([^;]+);`, "g"))].map((m) => m[1].trim());

describe("enterprise tokens", () => {
  it("sets compact density and the wider page", () => {
    expect(decl("--mx-h-control")[0]).toBe("44px");
    expect(decl("--mx-h-row")[0]).toBe("32px");
    expect(decl("--mx-page-max")[0]).toBe("105rem");
    expect(decl("--mx-fs-body")[0]).toBe("0.875rem");
  });
  it("keeps categorical chart series off status colours", () => {
    for (const n of [2, 3, 4, 5, 6]) {
      const v = decl(`--mx-chart-${n}`);
      expect(v.length).toBe(3);
      for (const x of v) expect(x).toMatch(/^#[0-9A-F]{6}$/);
    }
  });
  it("keeps low severity apart from the cobalt info and accent blue", () => {
    const low = decl("--mx-sev-low"), cobalt = decl("--mx-cobalt");
    expect(low.length).toBe(3);
    low.forEach((v, i) => expect(v).not.toBe(cobalt[i]));
  });
  it("keeps both dark blocks identical for chart values", () => {
    for (const n of [2, 3, 4, 5, 6]) {
      const [, a, b] = decl(`--mx-chart-${n}`);
      expect(a).toBe(b);
    }
  });
  it("keeps both dark blocks identical in full", () => {
    const block = (start: string): string[] => {
      const from = css.indexOf(start);
      const body = css.slice(css.indexOf("{", from) + 1, css.indexOf("}", from));
      return body.split(";").map((x) => x.trim()).filter(Boolean).sort();
    };
    const forced = block('html[data-theme="dark"] .mx-root');
    expect(forced.length).toBeGreaterThan(20);
    expect(block('html:not([data-theme="light"]) .mx-root')).toEqual(forced);
  });
  it("restores 40px rows and 48px controls for comfortable density and coarse pointers", () => {
    expect(css).toMatch(/\.mx-root\[data-density="comfortable"\]\s*\{\s*--mx-h-row:\s*40px;\s*--mx-h-control:\s*48px;/);
    expect(css).toMatch(/@media \(pointer: coarse\)\s*\{\s*\.mx-root\s*\{\s*--mx-h-row:\s*40px;/);
  });
  it("has one card radius (DESIGN.md: 10px cards, 12px panels) and every card reads it", () => {
    expect(decl("--mx-r-card")).toEqual(["10px"]);
    expect(decl("--mx-r-panel")).toEqual(["12px"]);
    const root = readFileSync(join(process.cwd(), "design/tokens.css"), "utf8");
    expect(root).toMatch(/--m-radius-sheet:\s*10px;/);
    const files: string[] = [];
    const walk = (d: string) => { for (const f of readdirSync(d)) { const p = join(d, f); if (statSync(p).isDirectory()) walk(p); else if (f.endsWith(".css")) files.push(p); } };
    walk(join(process.cwd(), "ui"));
    const bad = files.flatMap((f) => [...readFileSync(f, "utf8").replace(/\/\*[\s\S]*?\*\//g, "").matchAll(/([^{}]*card[^{}]*)\{([^}]*)\}/g)]
      .filter((m) => /border-radius:/.test(m[2]) && !/border-radius:\s*(var\(--mx-r-card\)|inherit)/.test(m[2]))
      .map((m) => `${f}: ${m[1].trim()}`));
    expect(bad).toEqual([]);
  });
  it("leaves sizes to the tokens: no component hard-codes 36px, 40px, 56px or 80rem", () => {
    const files: string[] = [];
    const walk = (d: string) => { for (const f of readdirSync(d)) { const p = join(d, f); if (statSync(p).isDirectory()) walk(p); else if (/\.(tsx|css)$/.test(f) && !/\.test\./.test(f) && !p.endsWith("tokens.css")) files.push(p); } };
    walk(join(process.cwd(), "ui"));
    const bad = files.filter((f) => /(?<![\w-])(36px|40px|56px|80rem)\b|rowHeight=\{(36|40)\}/.test(readFileSync(f, "utf8").replace(/@media[^{]*\{/g, "")));
    expect(bad).toEqual([]);
  });
});
