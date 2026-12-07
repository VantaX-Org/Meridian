import { existsSync, readdirSync, readFileSync, statSync } from "node:fs";
import { dirname, join, normalize, relative } from "node:path";
import { describe, expect, it } from "vitest";

/**
 * Enterprise elevation 3: every page under app/(app) renders the one PageHeader with its trail (crumbs). Follows each
 * page's imports into ui/screens. A page that only redirects, the kit gallery and the public share and status pages (own brand line, no shell) are exempt.
 */
const ROOT = join(__dirname, "..", "..");
// The Home screen is the D Fusion briefing: its own sentence headline, no PageHeader.
const EXEMPT = [/^app\/\(app\)\/page\.tsx$/, /^app\/\(app\)\/kit\//, /^app\/\(app\)\/share\//, /^app\/\(app\)\/status\//,
  // Direction D fusion pages: the mock heads them with an eyebrow and a sentence headline; the section tabs are their trail.
  /^app\/\(app\)\/insights\/(analytics\/)?page\.tsx$/];

function pages(dir: string): string[] {
  return readdirSync(dir).flatMap((n) => {
    const p = join(dir, n);
    return statSync(p).isDirectory() ? pages(p) : n === "page.tsx" ? [p] : [];
  });
}
function resolve(spec: string, from: string): string | null {
  const base = spec.startsWith("@/") ? join(ROOT, spec.slice(2)) : spec.startsWith(".") ? normalize(join(dirname(from), spec)) : null;
  if (!base) return null;
  for (const ext of [".tsx", ".ts", "/index.tsx", "/index.ts"]) if (existsSync(base + ext)) return base + ext;
  return null;
}
function closure(start: string): string[] {
  const seen = new Set<string>();
  const stack = [start];
  while (stack.length) {
    const f = stack.pop()!;
    if (seen.has(f)) continue;
    seen.add(f);
    for (const m of readFileSync(f, "utf8").matchAll(/from "([^"]+)"/g)) {
      const r = resolve(m[1], f);
      if (r && relative(ROOT, r).startsWith("ui/screens")) stack.push(r);
    }
  }
  return [...seen];
}

describe("every app page", () => {
  it("renders a PageHeader with a trail", () => {
    const missing = pages(join(ROOT, "app", "(app)"))
      .map((p) => ({ p, rel: relative(ROOT, p) }))
      .filter(({ p, rel }) => !EXEMPT.some((re) => re.test(rel)) && !/\bredirect\(/.test(readFileSync(p, "utf8")))
      .filter(({ p }) => !closure(p).some((f) => /<PageHeader\b[\s\S]{0,800}?crumbs=/.test(readFileSync(f, "utf8"))))
      .map(({ rel }) => rel);
    expect(missing).toEqual([]);
  });
});
