/**
 * Insights and Monitor screens (batch 8) in fixture mode: each route shows its title, at least one data row and no
 * middle dot, and the Aletheia chat opens from a screen with its scope.
 *
 *   PLAYWRIGHT_BASE_URL=http://localhost:3708 npx playwright test e2e/insights.spec.ts
 */

import { expect, test } from "@playwright/test";

const NAV = { timeout: 90_000 };
const ROW = "main tbody tr, main [role='listitem'], main li, main .b8-item";

const routes: [string, string][] = [
  ["/insights?fixture=1", "Insights"],
  ["/insights/score?fixture=1", "Score lens"],
  ["/insights/forecast?fixture=1", "Forecast"],
  ["/insights/value?fixture=1", "Value"],
  ["/monitor?fixture=1", "Monitor"],
  ["/monitor?fixture=1&view=objects", "Monitor"],
  ["/monitor?fixture=1&view=after-clean", "Monitor"],
  ["/monitor?fixture=1&view=learned", "Monitor"],
  ["/monitor?fixture=1&view=shifts", "Monitor"],
  ["/monitor?fixture=1&view=config", "Controls"],
  ["/monitor?fixture=1&view=contracts", "Controls"],
  ["/monitor?fixture=1&view=gate", "Controls"],
  ["/monitor?fixture=1&open=schedule", "Monitor"],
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

for (const [url, title] of routes) {
  test(`${url} shows its title and a data row`, async ({ page }) => {
    await page.goto(url, NAV);
    await expect(page.getByRole("heading", { level: 1, name: title })).toBeVisible(NAV);
    await expect(page.locator(ROW).locator("visible=true").first()).toBeVisible(NAV);
    expect(await page.locator("body").innerText()).not.toContain(String.fromCharCode(0xb7));
  });
}

test("Aletheia chat opens from the insights screen", async ({ page }) => {
  await page.goto("/insights?fixture=1", NAV);
  await page.getByRole("button", { name: "Ask Aletheia" }).first().click();
  await expect(page.getByRole("dialog")).toBeVisible();
});

test("Monitor objects reads as freshness lanes and opens an object", async ({ page }) => {
  test.setTimeout(240_000);
  await page.goto("/monitor?fixture=1&view=objects", NAV);
  const lanes = page.getByRole("list", { name: "Freshness" });
  await expect(lanes).toBeVisible(NAV);
  await expect(lanes.getByRole("listitem", { name: "Stale" }).getByText("accounts_receivable", { exact: true })).toBeVisible();
  const off = lanes.getByRole("listitem", { name: "Not scheduled" });
  await expect(off.getByRole("article")).toHaveCount(2);
  await expect(off.getByText("Paused", { exact: true })).toBeVisible();
  await expect(page.getByRole("img", { name: /^Freshness: Failed \d+, Stale 1, Due 1, Fresh \d+, Not scheduled 2$/ })).toBeVisible();
  await lanes.getByRole("listitem", { name: "Due" }).getByRole("link", { name: "Open the object" }).click();
  await expect(page).toHaveURL(/\/o\/[^/]+\/accounts-payable/, NAV);
});

const viewLanes: [string, string][] = [
  ["after-clean", "Rules after the clean"],
  ["learned", "Breaks by status"],
  ["shifts", "Field shifts by severity"],
  ["config", "Drift by rule impact"],
  ["contracts", "Contracts by breach"],
  ["gate", "Gate by object"],
];

for (const [view, label] of viewLanes) {
  test(`Monitor ${view} reads as lanes with a card`, async ({ page }) => {
    await page.goto(`/monitor?fixture=1&view=${view}`, NAV);
    const lanes = page.getByRole("list", { name: label });
    await expect(lanes).toBeVisible(NAV);
    await expect(lanes.getByRole("article").first()).toBeVisible();
  });
}
