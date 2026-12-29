// frontend/__tests__/journey-links.test.ts
import fs from "node:fs";
import path from "node:path";
import { describe, expect, it } from "vitest";
import nextConfig from "../next.config";

/**
 * Every in-app address the journey documents (docs/journeys/*.md, steps.json) must open something: a page under app/,
 * an Administration section (app/(app)/admin/[section] serves only the slugs in ui/screens/admin/sections.ts), or a
 * redirect in next.config.ts that lands on one of those. A journey that sends a reader to a dead address fails here.
 */
const JOURNEYS = path.resolve(__dirname, "../../docs/journeys");
const ROOT = path.resolve(__dirname, "../app");

const adminSlugs = new Set([...fs.readFileSync(path.resolve(__dirname, "../ui/screens/admin/sections.ts"), "utf8").matchAll(/^\s+"?([\w-]+)"?: \{ slug: /gm)].map((m) => m[1]));

/** Static pages as regexes: route groups dropped, `[x]` one segment, `[...x]` the rest. */
function pages(): RegExp[] {
  const out: RegExp[] = [];
  const walk = (dir: string, parts: string[]) => {
    for (const e of fs.readdirSync(dir, { withFileTypes: true })) {
      if (e.isDirectory()) {
        if (e.name.startsWith("_") || e.name === "api") continue;
        walk(path.join(dir, e.name), /^\(.*\)$/.test(e.name) ? parts : [...parts, e.name]);
      } else if (e.name === "page.tsx") {
        const segs = parts.map((p) => (/^\[\[?\.\.\./.test(p) ? "(?:/.*)?" : /^\[.*\]$/.test(p) ? "/[^/]+" : `/${p}`));
        out.push(new RegExp(`^${segs.join("") || "/"}$`));
      }
    }
  };
  walk(ROOT, []);
  return out;
}
const PAGES = pages();

/** Next's source syntax as a regex with named groups (`:name*` is the rest of the path). */
const sourceRe = (s: string) => new RegExp(`^${s.replace(/\/:(\w+)\*/g, "(?:/(?<$1>.*))?").replace(/:(\w+)(\((?:[^()]|\([^()]*\))*\))/g, "$2").replace(/:(\w+)/g, "(?<$1>[^/]+)")}$`);

/** The first unconditional redirect that takes `p`, as the address it lands on; null when none does. */
async function redirected(p: string): Promise<string | null> {
  for (const r of await nextConfig.redirects!()) {
    const m = r.has?.length ? null : sourceRe(r.source).exec(p);
    if (!m) continue;
    return r.destination.split("?")[0].replace(/\/?:(\w+)\*?/g, (_, n: string) => (m.groups?.[n] ? `/${m.groups[n]}` : "")) || "/";
  }
  return null;
}

async function opens(p: string, depth = 0): Promise<boolean> {
  const to = await redirected(p);
  if (to !== null) return depth < 4 && (to.startsWith("http") || (await opens(to, depth + 1)));
  const admin = /^\/admin\/([^/]+)/.exec(p);
  if (admin) return adminSlugs.has(admin[1]);
  return PAGES.some((re) => re.test(p));
}

/** Backticked in-app addresses in one markdown file, with `{id}` placeholders filled and the query dropped. */
function addresses(md: string): string[] {
  const found = new Set<string>();
  for (const m of md.matchAll(/`(\/[A-Za-z0-9_\-/{}.]*)(?:\?[^`]*)?`/g)) {
    if (m[1].includes("...")) continue;
    const p = m[1].replace(/\{[^}]*\}/g, "x").replace(/\/+$/, "") || "/";
    if (!/^\/(api|docs|img|opt|etc|var|usr|tmp|health|app|[A-Z]+\/)/.test(p) && !/\.\w{2,4}$/.test(p)) found.add(p);
  }
  return [...found];
}

describe("journey documents link to addresses that exist", () => {
  // friction-audit.md quotes the dead addresses it found, so it is the one file not checked.
  const files = fs.readdirSync(JOURNEYS).filter((f) => f.endsWith(".md") && f !== "friction-audit.md");
  it.each(files)("%s", async (f) => {
    const dead: string[] = [];
    for (const p of addresses(fs.readFileSync(path.join(JOURNEYS, f), "utf8"))) if (!(await opens(p))) dead.push(p);
    expect(dead).toEqual([]);
  });
  it("steps.json routes", async () => {
    const steps = JSON.parse(fs.readFileSync(path.join(JOURNEYS, "steps.json"), "utf8")) as { steps: { route: string }[] }[];
    const dead: string[] = [];
    for (const r of new Set(steps.flatMap((j) => j.steps.map((s) => s.route.split("?")[0].replace(/\{[^}]*\}|\[[^\]]*\]/g, "x"))))) if (!(await opens(r))) dead.push(r);
    expect(dead).toEqual([]);
  });
});
