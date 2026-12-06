/**
 * Draft rules (dry run, publish) and the clean-cycle upload with its rejected rows, in fixture mode.
 *
 *   PLAYWRIGHT_BASE_URL=http://localhost:3000 npx playwright test e2e/rule-drafts-clean-upload.spec.ts
 */

import { expect, test } from "@playwright/test";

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

test("a draft rule is tried on the data, then published", async ({ page }) => {
  await page.goto("/rules?view=drafts&fixture=1", NAV);
  const list = page.getByRole("group", { name: "Draft rules" });
  const row = list.getByRole("row").nth(1);
  await row.getByRole("button", { name: "Try it on the data" }).click();
  await expect(list.getByText(/of .* records fail$/).first()).toBeVisible(NAV);
  await row.getByRole("button", { name: "Publish" }).click();
  await expect(page.getByText("Rule published").first()).toBeVisible(NAV);
});

test("the clean-cycle upload applies the file and lists the rows it could not match", async ({ page }) => {
  test.setTimeout(240_000);
  await page.goto("/work?fixture=1", NAV);
  await page.getByRole("button", { name: "Show the clean board" }).click();
  await page.getByRole("button", { name: "Choose file" }).first().click();
  await page.getByLabel("Choose the cleaned file").setInputFiles({ name: "cleaned.xlsx", mimeType: "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet", buffer: Buffer.from("x") });
  await page.getByRole("button", { name: "Continue to review" }).click();
  await page.getByRole("button", { name: "Apply to PROD" }).click();
  await expect(page.getByText(/rows applied\. Rescoring\./).first()).toBeVisible(NAV);
  const unmatched = page.getByRole("group", { name: "Rows the upload could not match" });
  await expect(unmatched.getByText("000000000010099")).toBeVisible(NAV);
  await expect(page.getByRole("button", { name: "Download the rejected rows" })).toBeVisible();
});
