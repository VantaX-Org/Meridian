import { expect, test, type Page } from "@playwright/test";

/**
 * Shell acceptance (enterprise elevation, batch 2): the global bar names tenant, system, environment and zone at 1024px
 * and wider; preferences apply at once and survive reload; every control is reachable by keyboard; at 390px the
 * sections become a bottom tab bar and the switcher sits in the user menu.
 */
const ROUTES = ["/", "/o", "/work", "/load", "/monitor", "/runs", "/rules", "/insights", "/admin"];

test.beforeEach(async ({ page, baseURL }) => {
  await page.context().addCookies([{ name: "mn_session", value: "1", url: baseURL ?? "http://localhost:3000" }]);
  await page.route("**/api/v1/**", (route) => route.fulfill({ status: 404, contentType: "application/json", body: "{}" }));
});

async function open(page: Page, path: string) {
  await page.goto(`${path}${path.includes("?") ? "&" : "?"}fixture=1`, { timeout: 90_000 });
  await page.waitForLoadState("networkidle");
}

test.describe("at 1024px", () => {
  test.use({ viewport: { width: 1024, height: 800 } });
  for (const route of ROUTES) {
    test(`tenant, system and zone are visible on ${route}`, async ({ page }) => {
      await open(page, route);
      const bar = page.locator(".mx-topbar");
      await expect(bar.getByRole("button", { name: "Switch system" }).locator(".mx-ctx-tenant")).toBeVisible();
      await expect(bar.getByRole("button", { name: "Language, time zone and display" })).toBeVisible();
      await expect(bar.getByRole("button", { name: "Language, time zone and display" })).toHaveText(/^EN\S+?\d/);
    });
  }
  test("the environment badge follows the chosen system's record", async ({ page }) => {
    await open(page, "/");
    await expect(page.locator(".mx-topbar .mx-env")).toHaveCount(0);
    await open(page, "/o/ecc-production/material_master");
    await expect(page.locator(".mx-topbar .mx-env")).toHaveText("PROD");
  });
  test("every shell control is reachable by keyboard with visible focus", async ({ page }) => {
    await open(page, "/");
    await page.keyboard.press("Tab");
    await expect(page.getByRole("link", { name: "Skip to content" })).toBeFocused();
    const seen = new Set<string>();
    for (let i = 0; i < 30; i++) {
      await page.keyboard.press("Tab");
      const hit = await page.evaluate(() => {
        const el = document.activeElement as HTMLElement | null;
        if (!el?.closest(".mx-topbar, .mx-subbar")) return null;
        return { name: el.getAttribute("aria-label") ?? el.textContent?.trim() ?? "", outline: getComputedStyle(el).outlineStyle };
      });
      if (!hit) continue;
      expect(hit.outline, `focus ring on ${hit.name}`).not.toBe("none");
      seen.add(hit.name);
    }
    for (const name of ["Switch system", "Language, time zone and display", "Account menu", "Home", "Objects", "Clean", "Load", "Monitor"]) {
      expect([...seen].some((s) => s.startsWith(name)), `${name} reached`).toBe(true);
    }
  });
  test("language, density and theme apply at once and survive reload", async ({ page }) => {
    await open(page, "/");
    await page.getByRole("button", { name: "Language, time zone and display" }).click();
    await page.locator(".mx-loc-panel select").nth(3).selectOption("comfortable");
    await expect(page.locator(".mx-root").first()).toHaveAttribute("data-density", "comfortable");
    await page.locator(".mx-loc-panel select").nth(2).selectOption("dark");
    await expect(page.locator("html")).toHaveAttribute("data-theme", "dark");
    await page.locator(".mx-loc-panel select").nth(0).selectOption("de-DE");
    await expect(page.locator(".mx-root").first()).toHaveAttribute("lang", /^de/);
    await page.reload();
    await page.waitForLoadState("networkidle");
    await expect(page.locator("html")).toHaveAttribute("data-theme", "dark");
    await expect(page.locator(".mx-root").first()).toHaveAttribute("lang", /^de/);
    await expect(page.locator(".mx-root").first()).toHaveAttribute("data-density", "comfortable");
  });
  test("chords jump to their places", async ({ page }) => {
    await open(page, "/");
    for (const [key, path] of [["l", "/load"], ["m", "/monitor"], ["h", "/"]] as const) {
      await page.locator("body").press("g");
      await page.locator("body").press(key);
      await expect(page).toHaveURL(new RegExp(`^[^?]*//[^/]+${path === "/" ? "/" : path}(\\?|$)`));
    }
    await page.locator("body").press("?");
    await expect(page.getByRole("dialog")).toContainText("g u");
  });
});

test.describe("at 390px", () => {
  test.use({ viewport: { width: 390, height: 844 } });
  for (const route of ROUTES) {
    test(`bottom tab bar and no sideways scroll on ${route}`, async ({ page }) => {
      await open(page, route);
      const tabs = page.locator(".mx-sections");
      await expect(tabs).toBeVisible();
      const box = await tabs.boundingBox();
      expect(box && box.y + box.height).toBeGreaterThan(800);
      expect(await page.evaluate(() => document.documentElement.scrollWidth - document.documentElement.clientWidth)).toBeLessThanOrEqual(0);
    });
  }
  test("the switcher is in the user menu", async ({ page }) => {
    await open(page, "/");
    await page.getByRole("button", { name: "Account menu" }).click();
    await expect(page.locator(".mx-menu").getByRole("button", { name: "Switch system" })).toBeVisible();
  });
});
