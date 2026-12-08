/**
 * The Academy admin screen at /admin/academy in fixture mode: every tab and the user sheet, desktop and phone.
 *
 *   SHOTS=<dir> PLAYWRIGHT_BASE_URL=http://localhost:3711 npx playwright test e2e/admin-academy.spec.ts
 */

import { expect, test, type Page } from "@playwright/test";

const NAV = { timeout: 90_000 };
test.setTimeout(240_000);
const DOT = String.fromCharCode(0xb7);
const SHOTS = process.env.SHOTS;
const TABS = ["Completion", "Assignments", "Catalogue", "Reminders"];

test.beforeEach(async ({ page }) => {
  await page.context().addCookies([{ name: "mn_session", value: "1", domain: "localhost", path: "/" }]);
  await page.route("**/api/v1/**", (route) => route.fulfill({ status: 404, contentType: "application/json", body: "{}" }));
});

const shot = async (page: Page, name: string) => { if (SHOTS) await page.screenshot({ path: `${SHOTS}/academy-${name}.png`, fullPage: true }); };

for (const [form, size] of [["desktop", { width: 1440, height: 900 }], ["phone", { width: 390, height: 844 }]] as const) {
  test(`every tab and the user sheet, ${form}`, async ({ page }) => {
    await page.setViewportSize(size);
    await page.goto("/admin/academy?fixture=1", NAV);
    await expect(page.getByRole("heading", { level: 1, name: "Academy" })).toBeVisible(NAV);
    const main = page.locator("main");
    for (const name of TABS) {
      await page.getByRole("tab", { name }).click();
      await expect(page.getByRole("tab", { name })).toHaveAttribute("aria-selected", "true");
      await expect(main.locator("[aria-busy='true']")).toHaveCount(0, NAV);
      await shot(page, `${name.toLowerCase()}-${form}`);
      expect(await main.innerText()).not.toContain(DOT);
    }
    await page.getByRole("tab", { name: "Completion" }).click();
    await main.locator("button[title^='Open the details for'], button[title*='Open the details.']").first().click();
    await expect(page.getByRole("dialog")).toBeVisible(NAV);
    await shot(page, `sheet-${form}`);
    expect(await page.getByRole("dialog").innerText()).not.toContain(DOT);
  });
}
