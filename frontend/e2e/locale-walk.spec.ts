import { readdirSync, statSync } from "node:fs";
import { join } from "node:path";
import { expect, test, type Page } from "@playwright/test";

/**
 * The language and theme walk (enterprise elevation, batches 1 and 8). Every static route in app/(app) is opened in
 * fixture mode in en, de and ja, light and dark, at 1440px. A label is clipped when its box hides text it holds
 * (overflow hidden or an ellipsis) and the text is wider than the box, unless the element carries its full text as a
 * title (a long host or URL cut on purpose). The page itself must not scroll sideways.
 * WALK_ROUTES=/kit,/ limits the walk to the routes given.
 */
const appDir = join(__dirname, "..", "app", "(app)");
function routes(dir = appDir, base = ""): string[] {
  const out: string[] = [];
  for (const f of readdirSync(dir)) {
    const p = join(dir, f);
    if (!statSync(p).isDirectory()) { if (f === "page.tsx") out.push(base || "/"); continue; }
    if (f.startsWith("[") || f.startsWith("_")) continue;
    out.push(...routes(p, f.startsWith("(") ? base : `${base}/${f}`));
  }
  return out;
}
const list = process.env.WALK_ROUTES ? process.env.WALK_ROUTES.split(",") : routes().sort();
const LOCALES = ["en", "de-DE", "ja-JP"] as const;
const THEMES = ["light", "dark"] as const;

async function clipped(page: Page): Promise<string[]> {
  return page.evaluate(() => {
    const out: string[] = [];
    for (const el of Array.from(document.querySelectorAll<HTMLElement>("main *, header *, nav *"))) {
      if (!el.childNodes.length || el.closest("[aria-hidden='true'], .mx-dt, table, svg, [data-clip-ok]")) continue;
      const own = Array.from(el.childNodes).some((n) => n.nodeType === 3 && (n.textContent ?? "").trim());
      if (!own) continue;
      if (el.title && el.title.trim() === (el.textContent ?? "").trim()) continue; // truncated on purpose, full text on hover
      const cs = getComputedStyle(el);
      if (el.clientWidth <= 1 || cs.position === "absolute" && cs.clip.startsWith("rect")) continue; // screen-reader-only text
      const hides = cs.overflowX === "hidden" || cs.overflowX === "clip" || cs.textOverflow === "ellipsis";
      if (hides && el.scrollWidth > el.clientWidth + 1 && el.clientWidth > 0) out.push((el.textContent ?? "").trim().slice(0, 60));
    }
    return out;
  });
}

for (const locale of LOCALES) {
  for (const theme of THEMES) {
    test.describe(`walk ${locale} ${theme}`, () => {
      test.use({ viewport: { width: 1440, height: 900 } });
      test.beforeEach(async ({ page, baseURL }) => {
        await page.context().addCookies([{ name: "mn_session", value: "1", url: baseURL ?? "http://localhost:3000" }]);
        await page.route("**/api/v1/**", (route) => route.fulfill({ status: 404, contentType: "application/json", body: "{}" }));
        await page.addInitScript(([l, th]) => {
          try {
            localStorage.setItem("meridian:prefs", JSON.stringify({ locale: l, theme: th }));
            localStorage.setItem("meridian:theme", th);
          } catch { /* storage blocked: the walk then checks the defaults */ }
        }, [locale, theme]);
      });
      for (const route of list) {
        test(`${route}`, async ({ page }) => {
          await page.goto(`${route}?fixture=1`, { timeout: 90_000 });
          await page.waitForLoadState("networkidle");
          expect(new URL(page.url()).pathname, "stayed on the route").not.toBe("/sign-in");
          await expect(page.getByRole("main")).toBeVisible();
          const root = page.locator(".mx-root").first();
          await expect(root).toHaveAttribute("lang", new RegExp(`^${locale.slice(0, 2)}`));
          expect(await page.evaluate(() => document.documentElement.dataset.theme ?? "")).toBe(theme);
          expect(await clipped(page), "clipped labels").toEqual([]);
          const sideways = await page.evaluate(() => document.documentElement.scrollWidth - document.documentElement.clientWidth);
          expect(sideways, "horizontal scroll").toBeLessThanOrEqual(0);
        });
      }
    });
  }
}
