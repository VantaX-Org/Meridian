/**
 * Batch 4 work and approvals screens in fixture mode: title, one data row, no middle dot.
 *
 *   PLAYWRIGHT_BASE_URL=http://localhost:3704 npx playwright test e2e/work.spec.ts
 */

import { expect, test } from "@playwright/test";

const NAV = { timeout: 90_000 };
const ROUTES: [string, string][] = [
  ["/work", "Fix records"],
  ["/work/analytics", "Work analytics"],
  ["/work/requests", "Data requests"],
];

test.beforeEach(async ({ page }) => {
  await page.context().addCookies([{ name: "mn_session", value: "1", domain: "localhost", path: "/" }]);
  await page.addInitScript(() => {
    try {
      localStorage.setItem("meridian:theme", "light");
    } catch {
      /* blocked storage: the page falls back to the system scheme */
    }
  });
  await page.route("**/api/v1/**", (route) => route.fulfill({ status: 404, contentType: "application/json", body: "{}" }));
});

for (const [path, title] of ROUTES) {
  test(`${path} shows ${title}, a data row and no middle dot`, async ({ page }) => {
    await page.goto(`${path}${path.includes("?") ? "&" : "?"}fixture=1`, NAV);
    await expect(page.getByRole("heading", { level: 1, name: title })).toBeVisible(NAV);
    await expect(page.getByRole("row").nth(1)).toBeVisible(NAV);
    expect(await page.locator("body").innerText()).not.toContain(String.fromCharCode(183));
  });
}

test("the clean board sorts objects into gate lanes and opens an object's fixes", async ({ page }) => {
  test.setTimeout(240_000);
  await page.goto("/work?fixture=1", NAV);
  await page.getByRole("button", { name: "Show the clean board" }).click();
  const lanes = page.getByRole("list", { name: "Objects by gate" });
  await expect(lanes).toBeVisible(NAV);
  await expect(lanes.getByRole("listitem", { name: "70 to 85" }).getByRole("article")).toHaveCount(17);
  const over = lanes.getByRole("listitem", { name: "85 and over" });
  await expect(over.getByRole("article")).toHaveCount(7);
  await expect(page.getByRole("img", { name: /^Objects by gate: Under 70 0, 70 to 85 17, 85 and over 7, Not scored 0$/ })).toBeVisible();
  await over.getByRole("link", { name: "Fix this object" }).first().click();
  await expect(page).toHaveURL(/\/o\/[^/]+\/[a-z-]+\/fixes/, NAV);
});
