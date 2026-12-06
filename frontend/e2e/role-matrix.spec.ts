/**
 * Role matrix in the browser (docs/project/role-matrix.md). For every built-in role, in fixture mode: the More menu
 * offers Approvals only to roles holding `approve`, Approvals refuses the rest with the no-access state, and admin
 * Users opens only for roles holding `manage_users`.
 *
 *   PLAYWRIGHT_BASE_URL=http://localhost:3251 npx playwright test e2e/role-matrix.spec.ts
 */

import fs from "node:fs";
import path from "node:path";
import { expect, test, type Page } from "@playwright/test";

const ROLES: Record<string, string[]> = JSON.parse(
  fs.readFileSync(path.join(__dirname, "..", "lib", "api", "v2", "fixtures", "role-actions.json"), "utf8"),
).roles;
const withFixture = (route: string, role: string) => `${route}${route.includes("?") ? "&" : "?"}fixture=1&role=${role}`;
const noAccess = /You do not have access to/i;

async function prepare(page: Page) {
  await page.context().addCookies([{ name: "mn_session", value: "1", domain: "localhost", path: "/" }]);
  await page.route("**/api/v1/**", (route) => route.fulfill({ status: 404, contentType: "application/json", body: "{}" }));
}

test.describe.configure({ mode: "parallel" });

for (const [role, actions] of Object.entries(ROLES)) {
  const approves = actions.includes("approve");
  const managesUsers = actions.includes("manage_users");

  test(`${role}: nav, approvals and admin follow the role`, async ({ page }) => {
    test.setTimeout(240_000);
    await prepare(page);

    await test.step(`More menu ${approves ? "offers" : "hides"} Approvals`, async () => {
      await page.goto(withFixture("/", role), { timeout: 90_000 });
      await page.getByRole("button", { name: "More" }).first().click({ timeout: 30_000 });
      await expect(page.getByRole("menuitem").first()).toBeVisible({ timeout: 30_000 });
      await expect(page.getByRole("menuitem", { name: "Approvals", exact: true })).toHaveCount(approves ? 1 : 0);
    });

    await test.step(`Approvals ${approves ? "opens" : "refuses"}`, async () => {
      await page.goto(withFixture("/work?open=approvals", role), { timeout: 90_000 });
      const denied = page.getByText(noAccess).first();
      if (approves) await expect(denied).toHaveCount(0, { timeout: 15_000 });
      else await expect(denied).toBeVisible({ timeout: 30_000 });
    });

    await test.step(`admin Users ${managesUsers ? "opens" : "refuses"}`, async () => {
      await page.goto(withFixture("/admin/users", role), { timeout: 90_000 });
      const denied = page.getByText(noAccess).first();
      if (managesUsers) {
        await expect(page.getByRole("heading", { name: "Users" }).first()).toBeVisible({ timeout: 30_000 });
        await expect(denied).toHaveCount(0);
      } else await expect(denied).toBeVisible({ timeout: 30_000 });
    });
  });
}
