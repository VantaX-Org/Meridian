/**
 * The Wave 4 programme in fixture mode: predicted load errors and the match rate, the readiness forecast of a wave,
 * the cutover runbook and a load file's signed evidence.
 *
 *   PLAYWRIGHT_BASE_URL=http://localhost:3708 npx playwright test e2e/programme.spec.ts
 */

import { expect, test } from "@playwright/test";

const NAV = { timeout: 90_000 };

test.beforeEach(async ({ page }) => {
  await page.context().addCookies([{ name: "mn_session", value: "1", domain: "localhost", path: "/" }]);
  await page.route("**/api/v1/**", (route) => route.fulfill({ status: 404, contentType: "application/json", body: "{}" }));
});

test("read the predicted errors of a run and see the match rate after a comparison", async ({ page }) => {
  await page.goto("/load/runs/mig-0002?fixture=1&role=admin", NAV);
  await page.getByRole("tab", { name: /Load simulation/ }).click();
  await expect(page.getByText("Records judged")).toBeVisible(NAV);
  await expect(page.getByText("Base unit is not in the target's units of measurement")).toBeVisible();
  await page.getByRole("button", { name: "Compare now" }).click();
  await expect(page.getByText("Successes are inferred from the error log. Reconcile against the target for a measured rate.")).toBeVisible();
});

test("open a wave, switch to organisational units and open a forecast", async ({ page }) => {
  await page.goto("/load/waves/w-2?fixture=1&role=admin", NAV);
  await expect(page.getByText("Exit date")).toBeVisible(NAV);
  await page.getByRole("button", { name: "Organisational unit" }).click();
  await expect(page.getByText("Plant 2100")).toBeVisible();
  await page.getByRole("button", { name: "Object" }).click();
  await page.getByRole("button", { name: /Will miss/ }).first().click();
  await expect(page.getByRole("dialog", { name: "Forecast" })).toBeVisible();
  await expect(page.getByText(/not measured per person/)).toBeVisible();
});

test("build the cutover runbook and try a change", async ({ page }) => {
  await page.goto("/load/go-live?fixture=1&role=admin", NAV);
  await page.getByRole("tab", { name: "Cutover runbook" }).click();
  await page.getByRole("button", { name: "Build from the load order" }).click();
  await expect(page.getByText("Predicted duration")).toBeVisible(NAV);
  await page.getByRole("button", { name: "Try a change" }).click();
  await page.getByLabel(/Loads at the same time/).fill("1");
  await page.getByRole("button", { name: "Try it" }).click();
  await expect(page.getByText("Trial, not saved")).toBeVisible();
});

test("open a load file's evidence and verify it", async ({ page }) => {
  await page.goto("/load/runs/mig-0002?fixture=1&role=admin", NAV);
  await page.getByRole("tab", { name: /Load files/ }).click();
  await page.getByRole("button", { name: /Landed with differences/ }).click();
  const sheet = page.getByRole("dialog", { name: "Evidence pack" });
  await expect(sheet.getByText("Key fingerprint")).toBeVisible(NAV);
  await sheet.getByRole("button", { name: "Verify now" }).click();
  await expect(sheet.getByText(/The signature matches the hash/)).toBeVisible();
});
