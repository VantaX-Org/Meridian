/**
 * Records and stewardship in fixture mode: compare a pair record by record, then decide a duplicate pair on one record.
 *
 *   PLAYWRIGHT_BASE_URL=http://localhost:3713 npx playwright test e2e/records-stewardship.spec.ts
 */

import { expect, test } from "@playwright/test";

const NAV = { timeout: 90_000 };

test.beforeEach(async ({ page }) => {
  test.setTimeout(150_000); // first hit of each route compiles it in dev
  await page.context().addCookies([{ name: "mn_session", value: "1", domain: "localhost", path: "/" }]);
  await page.route("**/api/v1/**", (route) => route.fulfill({ status: 404, contentType: "application/json", body: "{}" }));
});

test("compare: one difference opens the record in source and target", async ({ page }) => {
  await page.goto("/load/compare/pair-0001?fixture=1", NAV);
  await expect(page.getByRole("heading", { level: 1, name: "ECC production to S/4HANA quality" })).toBeVisible(NAV);
  const diffs = page.getByRole("group", { name: "Differences" });
  await diffs.locator("tbody tr[aria-selected]").first().click();
  await expect(page.getByRole("group", { name: "Fields of this record" })).toBeVisible(NAV);
});

test("decision: merge a duplicate pair from the record", async ({ page }) => {
  await page.goto("/o/ecc-production/material-master/records/000000000010004711?fixture=1", NAV);
  await expect(page.getByText("Duplicates of this record")).toBeVisible(NAV);
  await page.getByRole("region", { name: "Duplicates of this record" }).getByRole("gridcell", { name: "000000000010006640" }).click();
  await expect(page.getByText("After the merge")).toBeVisible(NAV);
  await page.getByLabel("Reason for your decision").fill("Same seal kit entered twice");
  await page.getByRole("button", { name: "Merge these records" }).click();
  await page.getByRole("alertdialog").getByRole("button", { name: "Merge", exact: true }).click();
  await expect(page.getByText(/is folded into it/)).toBeVisible(NAV);
});
