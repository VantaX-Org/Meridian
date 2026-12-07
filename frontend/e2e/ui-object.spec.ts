/**
 * The object analysis screen at /o/{system}/{module}/analysis in fixture mode: the header, the score against the gates
 * and the rule grid, then a selected rule and its detail tabs, and the Aletheia chat opened from the global bar.
 *
 *   PLAYWRIGHT_BASE_URL=http://localhost:3700 npx playwright test e2e/ui-object.spec.ts
 */

import { expect, test } from "@playwright/test";

const URL = "/o/ecc-production/material-master/analysis?fixture=1";
const NAV = { timeout: 90_000 };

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

test("object analysis shows header, score and rule grid, and a rule opens the detail tabs", async ({ page }) => {
  await page.goto(URL, NAV);
  await expect(page.getByRole("heading", { level: 1, name: "Material master" })).toBeVisible(NAV);
  await expect(page.getByRole("link", { name: "Fix records" })).toBeVisible();
  await expect(page.getByRole("img", { name: /score/i }).first()).toBeVisible();
  const grid = page.getByRole("group", { name: "Every measured rule" });
  await expect(grid).toBeVisible();
  await grid.focus();
  await page.keyboard.press("j");
  await page.keyboard.press("Enter");
  await expect(page.getByRole("tab", { name: "Overview" })).toBeVisible();
  await page.getByRole("tab", { name: "Why" }).click();
  await expect(page.getByRole("link", { name: "Open the rule", exact: true })).toBeVisible();
});

test("Aletheia chat opens from the global bar and answers with evidence", async ({ page }) => {
  await page.goto(URL, NAV);
  await expect(page.getByRole("heading", { level: 1, name: "Material master" })).toBeVisible(NAV);
  await page.getByRole("button", { name: "Ask Aletheia" }).first().click();
  const dialog = page.getByRole("dialog", { name: "Aletheia" });
  await expect(dialog).toBeVisible();
  await dialog.getByRole("button", { name: "What should I clean first?" }).click();
  await expect(dialog.getByRole("link", { name: "Review fixes" })).toBeVisible();
});
