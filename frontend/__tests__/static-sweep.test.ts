// frontend/__tests__/static-sweep.test.ts
import fs from "node:fs";
import path from "node:path";
import { describe, expect, it } from "vitest";
import nextConfig from "../next.config";
import { en } from "../lib/v2/i18n/en";

/**
 * A static sweep of the whole interface, the cheap half of the QA pass (the crawl in e2e/sweep-crawl.spec.ts is the
 * clicking half): every page file exports a page, every internal address written in the code opens a page or a
 * redirect, every button does something, and no placeholder copy reaches a person.
 */
const FRONTEND = path.resolve(__dirname, "..");

function sources(dirs: string[], ext: RegExp): string[] {
  const out: string[] = [];
  const walk = (dir: string) => {
    for (const e of fs.readdirSync(dir, { withFileTypes: true })) {
      const p = path.join(dir, e.name);
      if (e.isDirectory()) {
        if (e.name === "node_modules" || e.name === "__tests__" || e.name === "testing" || e.name === "fixtures") continue;
        walk(p);
      } else if (ext.test(e.name) && !/\.(test|spec|stories)\./.test(e.name)) out.push(p);
    }
  };
  dirs.forEach((d) => walk(path.join(FRONTEND, d)));
  return out;
}

const pages = sources(["app"], /^page\.tsx$/);

/** Every page under app/ as a regex: route groups dropped, `[x]` one segment, `[[...x]]` any tail. */
const live = pages.map((file) => {
  const parts = path.relative(path.join(FRONTEND, "app"), path.dirname(file)).split(path.sep).filter((p) => p && !/^\(.*\)$/.test(p));
  const segs = parts.map((p) => (/^\[\[?\.\.\./.test(p) ? "(?:/.*)?" : /^\[.*\]$/.test(p) ? "/[^/]+" : `/${p}`));
  return new RegExp(`^${segs.join("") || "/"}/?$`);
});

/** Next's redirect source syntax as a regex; only unconditional rules count, a query rule is not a catch-all. */
const sourcePattern = (source: string) =>
  new RegExp(`^${source.replace(/\/:(\w+)\*/g, "(?:/.*)?").replace(/:(\w+)(\((?:[^()]|\([^()]*\))*\))/g, "$2").replace(/:(\w+)/g, "[^/]+")}$`);

/** The internal addresses the code navigates to, `${...}` read as one sample segment. */
function writtenLinks(): { file: string; link: string }[] {
  const re = /(?:href=\{?|href:\s*|router\.(?:push|replace)\(|withFixture\(|navigate\()\s*(["'`])(\/[^"'`]*)\1/g;
  const out: { file: string; link: string }[] = [];
  for (const file of sources(["app", "ui", "lib"], /\.tsx?$/)) {
    for (const m of fs.readFileSync(file, "utf8").matchAll(re)) {
      const link = m[2].replace(/\$\{[^}]*\}/g, "X1").split(/[?#]/)[0];
      if (link.startsWith("/api/") || link.startsWith("//")) continue;
      out.push({ file: path.relative(FRONTEND, file), link });
    }
  }
  return out;
}

describe("static sweep", () => {
  it("every page file exports a default page", () => {
    expect(pages.length).toBeGreaterThan(80);
    for (const file of pages) expect(fs.readFileSync(file, "utf8"), file).toMatch(/export default|export \{ default/);
  });

  it("every internal address in the code opens a page or a permanent redirect", async () => {
    const rules = (await nextConfig.redirects!()).filter((r) => !r.has?.length).map((r) => sourcePattern(r.source));
    const links = writtenLinks();
    expect(links.length).toBeGreaterThan(40);
    const dead = links.filter(({ link }) => !live.some((re) => re.test(link)) && !rules.some((re) => re.test(link)));
    expect(dead.map((d) => `${d.file}: ${d.link}`)).toEqual([]);
  });

  it("no link goes to an address that only bounces somewhere unrelated", () => {
    // /systems redirects to Home; the systems list lives at /s.
    const bounce = writtenLinks().filter(({ link }) => link === "/systems");
    expect(bounce.map((d) => d.file)).toEqual([]);
  });

  it("every button has a handler, an address, a submit role or forwarded props", () => {
    const loose: string[] = [];
    for (const file of sources(["app", "ui", "lib"], /\.tsx$/)) {
      const s = fs.readFileSync(file, "utf8");
      for (const m of s.matchAll(/<(Button|button|IconButton)\b/g)) {
        // Read to the end of the opening tag, skipping `>` inside braces and double-quoted attributes.
        let i = m.index! + m[0].length;
        let depth = 0;
        let quoted = false;
        for (; i < s.length; i++) {
          const c = s[i];
          if (quoted) { if (c === '"') quoted = false; continue; }
          if (depth === 0 && c === '"') quoted = true;
          else if (c === "{") depth++;
          else if (c === "}") depth--;
          else if (c === ">" && depth === 0) break;
        }
        const tag = s.slice(m.index!, i + 1);
        if (!/onClick|href=|type=\{?["']submit|\{\.\.\.|asChild|onSelect|onPointerDown|onMouseDown|formAction/.test(tag)) {
          loose.push(`${path.relative(FRONTEND, file)}:${s.slice(0, m.index!).split("\n").length}`);
        }
      }
    }
    expect(loose).toEqual([]);
  });

  it("no placeholder or unfinished copy reaches a person", () => {
    const bad = /\b(coming soon|lorem ipsum|TODO|TBD|FIXME|not yet implemented|placeholder text|under construction)\b/i;
    expect(Object.values(en).filter((v) => bad.test(String(v)))).toEqual([]);
  });

  it("English copy avoids filler words that read as machine written", () => {
    const filler = /\b(seamless(ly)?|leverag(e|es|ing)|unlock(s|ing)?|empower(s|ing)?|effortless(ly)?|delve|cutting-edge|game-chang\w*|supercharg\w*|elevate)\b/i;
    expect(Object.values(en).filter((v) => filler.test(String(v)))).toEqual([]);
  });
});
