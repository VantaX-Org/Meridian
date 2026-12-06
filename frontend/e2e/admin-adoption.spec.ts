/**
 * The adoption screen at /admin/adoption in fixture mode: who signs in and who has done the help lessons.
 *
 *   PLAYWRIGHT_BASE_URL=http://localhost:3711 npx playwright test e2e/admin-adoption.spec.ts
 */

import { expect, test } from "@playwright/test";

const NAV = { timeout: 90_000 };
test.setTimeout(180_000);
const DOT = String.fromCharCode(0xb7);

test.beforeEach(async ({ page }) => {
  await page.context().addCookies([{ name: "mn_session", value: "1", domain: "localhost", path: "/" }]);
  await page.route("**/api/v1/**", (route) => route.fulfill({ status: 404, contentType: "application/json", body: "{}" }));
});

test("lists people with lessons and status, filters, and opens the lessons not done", async ({ page }) => {
  await page.goto("/admin/adoption?fixture=1", NAV);
  await expect(page.getByRole("heading", { level: 1, name: "Adoption" })).toBeVisible(NAV);
  const main = page.locator("main");
  await expect(main.getByRole("progressbar").first()).toBeVisible(NAV);
  await expect(main.getByText("Never signed in").first()).toBeVisible();
  await main.getByLabel("Status").selectOption("pending");
  await main.locator("button[title^='Show the lessons']").first().click();
  await expect(page.getByRole("dialog").getByText(/Lessons not done \(\d+\)/)).toBeVisible();
  expect(await main.innerText()).not.toContain(DOT);
});
