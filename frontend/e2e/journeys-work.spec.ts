/**
 * The work, requests, approvals and monitor journeys in fixture mode: every toolbar, tab, filter and action on
 * /work (with its triage, exceptions and approvals sheets), /work/analytics, /work/requests, /requests and its
 * new, detail, analytics and workflow screens, /monitor and /monitor/controls, each click asserting what the user sees.
 *
 *   PLAYWRIGHT_BASE_URL=http://localhost:3747 npx playwright test e2e/journeys-work.spec.ts
 */

import { expect, test, type Page } from "@playwright/test";

const NAV = { timeout: 90_000 };

test.beforeEach(async ({ page }) => {
  test.setTimeout(180_000);
  await page.context().addCookies([{ name: "mn_session", value: "1", domain: "localhost", path: "/" }]);
  await page.addInitScript(() => { try { localStorage.setItem("meridian:theme", "light"); } catch { /* storage off */ } });
  await page.route("**/api/v1/**", (route) => route.fulfill({ status: 404, contentType: "application/json", body: "{}" }));
});

const go = async (page: Page, path: string) => {
  const errs: string[] = [];
  page.on("pageerror", (e) => errs.push(e.message));
  await page.goto(`${path}${path.includes("?") ? "&" : "?"}fixture=1`, NAV);
  return errs;
};
const toast = (page: Page, tone: "good" | "bad") => page.locator(`.mx-toasts .mx-toast[data-tone=${tone}]`).last();
const main = (page: Page) => page.locator("main");

test("work: clean board, segments, rule rail, set one value, export, import and more tools", async ({ page }) => {
  const errs = await go(page, "/work");
  await expect(page.getByTestId("fix-grid")).toBeVisible(NAV);

  await page.getByRole("button", { name: "Show the clean board" }).click();
  await expect(page.locator("#fix-board")).toBeVisible();
  await page.getByRole("button", { name: "Hide the clean board" }).click();
  await expect(page.locator("#fix-board")).toHaveCount(0);

  for (const seg of ["With a proposal", "Needs a person", "Decided", "All"]) {
    const chip = main(page).getByRole("button", { name: seg, exact: true }).first();
    await chip.click();
    await expect(chip).toHaveAttribute("aria-pressed", "true");
  }

  const setOne = page.getByRole("button", { name: "Set one value for selected" });
  await expect(setOne).toBeDisabled();
  // a rule button's name starts with its severity, then the rule id
  await main(page).getByRole("navigation", { name: "Rules over tolerance" }).getByRole("button", { name: /MM0\d\d/ }).first().click();
  await expect(page.getByTestId("rule-head")).toBeVisible();
  await expect(setOne).toBeEnabled();
  await setOne.click();
  // a confirm step, so it is an alertdialog
  const dlg = page.getByRole("alertdialog", { name: "Set one value for selected" });
  await dlg.getByRole("textbox").fill("KG");
  await dlg.getByRole("button", { name: "Set the value" }).click();
  await expect(toast(page, "good")).toContainText("values set");

  await page.getByRole("button", { name: "Export workbook" }).click();
  const dl = page.waitForEvent("download", { timeout: 30_000 }).catch(() => null);
  // the export popover picks a format (one radio here), then Export
  const exp = page.getByRole("dialog", { name: "Export workbook" });
  await expect(exp.getByRole("radio", { name: "Excel workbook" })).toBeChecked();
  await exp.getByRole("button", { name: "Export", exact: true }).click();
  const file = await dl;
  if (!file) await expect(page.locator(".mx-toasts .mx-toast").last()).toBeVisible();

  await page.getByRole("button", { name: "Import workbook" }).click();
  await expect(page.getByRole("dialog", { name: "Import workbook" })).toBeVisible();
  await page.getByRole("dialog", { name: "Import workbook" }).getByRole("button", { name: "Close" }).first().click();
  await expect(page.getByRole("dialog", { name: "Import workbook" })).toHaveCount(0);

  await page.getByRole("button", { name: "More tools" }).click();
  await page.getByRole("menuitem", { name: "Save this view" }).click();
  await expect(page.getByRole("alertdialog", { name: "Name this view" })).toBeVisible();
  await page.getByRole("alertdialog", { name: "Name this view" }).getByRole("textbox").fill("Seals");
  await page.getByRole("alertdialog", { name: "Name this view" }).getByRole("button", { name: "Save this view" }).click();
  await expect(toast(page, "good")).toContainText("View saved.");

  await page.getByRole("button", { name: "Shortcuts" }).click();
  await expect(page.getByText("Shift+A").first()).toBeVisible();
  await page.keyboard.press("Escape");
  expect(errs).toEqual([]);
});

test("work: row accept, reject and load more on the grid", async ({ page }) => {
  await go(page, "/work");
  const grid = page.getByTestId("fix-grid");
  await expect(grid).toBeVisible(NAV);
  const before = Number(/^(\d+)/.exec(await page.getByTestId("decision-sentence").innerText())?.[1]);
  await grid.getByRole("button", { name: "Accept" }).first().click();
  await expect.poll(async () => Number(/^(\d+)/.exec(await page.getByTestId("decision-sentence").innerText())?.[1]), NAV).toBe(before + 1);
  // a rejected fix leaves the list and is not a load-file draft, so the draft count stays where the accept left it
  const rej = grid.getByRole("button", { name: /^Reject / }).first();
  const label = String(await rej.getAttribute("aria-label"));
  await rej.click();
  const why = page.getByTestId("reject-dialog");
  await expect(why).toBeVisible();
  await why.getByRole("button", { name: "The proposed value is wrong" }).click();
  await expect(why).toHaveCount(0);
  await expect(grid.getByRole("button", { name: label, exact: true })).toHaveCount(0, NAV);
  expect(Number(/^(\d+)/.exec(await page.getByTestId("decision-sentence").innerText())?.[1])).toBe(before + 1);
  const more = page.getByRole("button", { name: "Load more" });
  if (await more.count()) {
    const rows = await grid.getByRole("row").count();
    await more.click();
    await expect.poll(() => grid.getByRole("row").count(), NAV).toBeGreaterThan(rows);
  }
});

test("triage sheet: buckets, sort, pick and bulk apply", async ({ page }) => {
  const errs = await go(page, "/work?open=triage");
  const sheet = page.getByRole("dialog").first();
  const buckets = sheet.getByRole("group", { name: "Buckets" });
  await expect(buckets.getByRole("button", { name: /^Overdue/ })).toBeVisible(NAV);
  for (const b of [/^Later/, /^Due today/, /^Overdue/]) {
    const chip = buckets.getByRole("button", { name: b });
    await chip.click();
    await expect(chip).toHaveAttribute("aria-pressed", "true");
  }
  const apply = sheet.getByRole("button", { name: /^Apply to \d+ items/ });
  await expect(apply).toBeDisabled();
  await sheet.getByRole("checkbox", { name: /^Pick / }).first().check();
  await expect(apply).toBeEnabled();
  await apply.click();
  await page.getByRole("alertdialog", { name: "Apply this action?" }).getByRole("button", { name: "Apply" }).click();
  await expect(page.locator(".mx-toasts .mx-toast, [role=status]").last()).toBeVisible();
  await sheet.getByRole("button", { name: "Close" }).first().click();
  await expect(page).not.toHaveURL(/open=triage/);
  expect(errs).toEqual([]);
});

test("exceptions sheet: tabs, status filters, raise and export sign-offs", async ({ page }) => {
  const errs = await go(page, "/work?open=exceptions");
  const sheet = page.getByRole("dialog").first();
  await expect(sheet.getByRole("tab", { name: "Exceptions" })).toBeVisible(NAV);
  for (const s of ["Open", "Investigating", "Resolved", "All"]) {
    const b = sheet.getByRole("button", { name: s, exact: true }).first();
    await b.click();
    await expect(b).toHaveAttribute("aria-pressed", "true");
  }
  const raise = sheet.getByRole("button", { name: "Raise exception" });
  await expect(raise).toBeDisabled();
  await sheet.getByLabel("Title", { exact: true }).fill("Plant 1000 seals blocked");
  await sheet.getByLabel("What happened").fill("Material type ERSA rows without a base unit");
  await raise.click();
  await expect(toast(page, "good")).toContainText("Exception raised.");
  for (const tab of ["Rules", "Billing", "SAP monitor", "Exceptions"]) {
    await sheet.getByRole("tab", { name: tab }).click();
    await expect(sheet.getByRole("tab", { name: tab })).toHaveAttribute("aria-selected", "true");
  }
  expect(errs).toEqual([]);
});

test("approvals sheet: batches, send to SAP and a refused write-back shows the reason", async ({ page }) => {
  const errs = await go(page, "/work?open=approvals");
  const sheet = page.getByRole("dialog").last();
  await expect(sheet.getByRole("tab", { name: "Batches" })).toBeVisible(NAV);
  await sheet.getByRole("tab", { name: "Send to SAP" }).click();
  await expect(sheet.getByRole("tab", { name: "Send to SAP" })).toHaveAttribute("aria-selected", "true");
  const approve = sheet.getByRole("button", { name: "Approve" }).first();
  if (await approve.count()) {
    await approve.click();
    await expect(toast(page, "bad")).toContainText("Live SAP write-back is off");
  }
  await sheet.getByRole("tab", { name: "Batches" }).click();
  expect(errs).toEqual([]);
});

test("approvals sheet: a draft batch with open documents needs a second approver", async ({ page }) => {
  const errs = await go(page, "/work?open=approvals");
  const sheet = page.getByRole("dialog").last();
  await sheet.getByText("Purchasing and MRP data").first().click();
  await expect(sheet.getByText("Gate: enforce")).toBeVisible(NAV);
  await expect(sheet.getByText("A second person must approve this because of open documents")).toBeVisible(NAV);
  await expect(sheet.getByTestId("evidence-line")).toContainText("Documents created before");
  expect(errs).toEqual([]);
});

test("work analytics and work requests", async ({ page }) => {
  let errs = await go(page, "/work/analytics");
  await page.getByRole("button", { name: "Show as table" }).first().click();
  // DataTable renders role=grid, and the switch now offers the chart back
  await expect(main(page).getByRole("grid").first()).toBeVisible(NAV);
  await expect(main(page).getByRole("button", { name: "Show as chart" }).first()).toHaveAttribute("aria-pressed", "true");
  expect(errs).toEqual([]);

  errs = await go(page, "/work/requests");
  for (const tab of ["All requests", "Asked of me"]) {
    await main(page).getByRole("tab", { name: tab }).click();
    await expect(main(page).getByRole("tab", { name: tab })).toHaveAttribute("aria-selected", "true");
  }
  // New request is a third tab with the form in its panel
  await main(page).getByRole("tab", { name: "New request" }).click();
  await expect(main(page).getByRole("tabpanel", { name: "New request" })).toBeVisible();
  expect(errs).toEqual([]);
});

test("requests list: views and links", async ({ page }) => {
  const errs = await go(page, "/requests");
  const views = main(page).getByRole("group", { name: "Request views" });
  for (const v of ["To approve", "All requests", "My requests", "All requests"]) {
    await views.getByRole("button", { name: v, exact: true }).click();
    await expect(views.getByRole("button", { name: v, exact: true })).toHaveAttribute("aria-pressed", "true");
  }
  await expect(main(page).getByText("CR-1001").first()).toBeVisible(NAV);
  await main(page).getByRole("link", { name: "Workflows" }).click();
  await expect(page).toHaveURL(/\/requests\/workflows/, NAV);
  await page.goBack();
  await main(page).getByRole("link", { name: "Process analytics" }).click();
  await expect(page).toHaveURL(/\/requests\/analytics/, NAV);
  await page.goBack();
  await main(page).getByRole("link", { name: "New request" }).click();
  await expect(page).toHaveURL(/\/requests\/new/, NAV);
  expect(errs).toEqual([]);
});

test("new request: save draft, validate, entry rules tabs and submit", async ({ page }) => {
  const errs = await go(page, "/requests/new");
  await expect(page.getByRole("button", { name: "Save draft" })).toBeVisible(NAV);
  await main(page).getByRole("textbox").first().fill("Seal kit for plant 1000");
  // a draft must propose at least one field, as the API requires
  await main(page).getByRole("textbox", { name: /MAKT\.MAKTX/ }).fill("Seal kit");
  await page.getByRole("button", { name: "Save draft" }).click();
  await expect(toast(page, "good")).toContainText("Draft saved");
  await page.getByRole("button", { name: "Save draft" }).click();
  await expect(toast(page, "good")).toContainText("Draft saved");
  await page.getByRole("button", { name: "Validate" }).click();
  await expect(page.getByText("Checks before submission")).toBeVisible(NAV);
  for (const tab of ["Derivations", "Critical fields", "Defaults"]) {
    await main(page).getByRole("tab", { name: tab }).click();
    await expect(main(page).getByRole("tab", { name: tab })).toHaveAttribute("aria-selected", "true");
  }
  await page.getByRole("button", { name: "Submit" }).click();
  await expect(page).toHaveURL(/\/requests\/CR-/, NAV);
  await expect(main(page).getByText("Four-eyes approval").first()).toBeVisible(NAV);
  expect(errs).toEqual([]);
});

test("request detail: comment, approve, and a draft validates, submits and cancels", async ({ page }) => {
  let errs = await go(page, "/requests/CR-1001");
  // comments live on their own tab, named with its count
  await main(page).getByRole("tab", { name: /^Comments/ }).click();
  await main(page).getByRole("textbox").last().fill("Checked the seal size with the plant.");
  await main(page).getByRole("button", { name: "Post comment" }).click();
  await expect(main(page).getByText("Checked the seal size with the plant.")).toBeVisible(NAV);
  // the approve action sits on the Approval tab
  await main(page).getByRole("tab", { name: "Approval" }).click();
  await main(page).getByRole("button", { name: "Approve" }).first().click();
  await expect(main(page).getByRole("button", { name: "Approve" })).toHaveCount(0, NAV);
  expect(errs).toEqual([]);

  errs = await go(page, "/requests/CR-1004");
  await main(page).getByRole("button", { name: "Validate" }).click();
  await expect(page.getByText("Checks before submission")).toBeVisible(NAV);
  await main(page).getByRole("button", { name: "Submit" }).click();
  await expect(main(page).getByText("Four-eyes approval").first()).toBeVisible(NAV);
  await main(page).getByRole("button", { name: "Cancel request" }).click();
  await page.getByRole("alertdialog").getByRole("button", { name: /Cancel request|Confirm/ }).last().click();
  await expect(main(page).getByRole("button", { name: "Cancel request" })).toHaveCount(0, NAV);
  expect(errs).toEqual([]);
});

test("workflows and request analytics", async ({ page }) => {
  let errs = await go(page, "/requests/workflows");
  for (const tab of ["My tasks", "Instances", "Definitions"]) {
    await main(page).getByRole("tab", { name: tab }).click();
    await expect(main(page).getByRole("tab", { name: tab })).toHaveAttribute("aria-selected", "true");
  }
  // the definition detail switches between steps and facts with tabs
  for (const tab of ["Facts and rules", "Steps"]) {
    await main(page).getByRole("tab", { name: tab }).first().click();
    await expect(main(page).getByRole("tab", { name: tab }).first()).toHaveAttribute("aria-selected", "true");
  }
  await main(page).getByRole("button", { name: "New version" }).first().click();
  await expect(page.getByRole("dialog").last()).toBeVisible();
  await page.keyboard.press("Escape");
  await main(page).getByRole("button", { name: "New workflow" }).click();
  await expect(page.getByRole("dialog").last()).toBeVisible();
  await page.keyboard.press("Escape");
  await main(page).getByRole("link", { name: "Back to requests" }).click();
  await expect(page).toHaveURL(/\/requests(\?|$)/, NAV);
  expect(errs).toEqual([]);

  errs = await go(page, "/requests/analytics");
  const sel = main(page).getByRole("combobox");
  await expect(sel.first()).toBeVisible(NAV);
  for (let i = 0; i < (await sel.count()); i++) {
    const opts = await sel.nth(i).locator("option").evaluateAll((o) => o.map((x) => (x as HTMLOptionElement).value));
    if (opts.length > 1) await sel.nth(i).selectOption(opts[opts.length - 1]);
  }
  await expect(main(page).locator("h1")).toBeVisible();
  expect(errs).toEqual([]);
});

test("monitor: tabs, severity chips, acknowledge and controls", async ({ page }) => {
  let errs = await go(page, "/monitor");
  await expect(main(page).getByRole("tab", { name: "Feed" })).toBeVisible(NAV);
  const high = main(page).getByRole("button", { name: "High", exact: true });
  await high.click();
  await expect(high).toHaveAttribute("aria-pressed", "true");
  await main(page).getByRole("button", { name: "Monitors breaking", exact: true }).click();
  await expect(high).not.toHaveAttribute("aria-pressed", "true");
  const ack = main(page).getByRole("button", { name: "Acknowledge", exact: true });
  const n = await ack.count();
  if (n) {
    await ack.first().click();
    await expect.poll(() => ack.count(), NAV).toBeLessThan(n);
  }
  await main(page).getByRole("button", { name: "More" }).click();
  const low = page.getByRole("menuitem", { name: "Acknowledge all low" });
  if (await low.isEnabled()) {
    await low.click();
    await expect(page.locator(".mx-toasts .mx-toast").last()).toBeVisible();
  } else {
    await page.keyboard.press("Escape");
  }
  for (const tab of ["Objects", "After a clean", "Learned", "Field shifts", "Feed"]) {
    await main(page).getByRole("tab", { name: tab }).click();
    await expect(main(page).getByRole("tab", { name: tab })).toHaveAttribute("aria-selected", "true");
  }
  await main(page).getByRole("button", { name: "More" }).click();
  await page.getByRole("menuitem", { name: "Open the controls" }).click();
  await expect(page).toHaveURL(/\/monitor\/controls/, NAV);
  expect(errs).toEqual([]);

  errs = await go(page, "/monitor/controls");
  for (const tab of ["Contracts", "Gate", "Schedule", "Configuration"]) {
    await main(page).getByRole("tab", { name: tab }).click();
    await expect(main(page).getByRole("tab", { name: tab })).toHaveAttribute("aria-selected", "true");
  }
  expect(errs).toEqual([]);
});

test("work: decisions to review, from the queue to the sheet to keeping a decision", async ({ page }) => {
  const errs = await go(page, "/work/queues?review=source_edit");
  await expect(main(page).getByRole("heading", { name: "Decisions to review" })).toBeVisible(NAV);
  await expect(main(page).getByText(/Changed by SAPUSER42 with MM02 on/)).toBeVisible(NAV);
  await expect(main(page).getByText("This record had already changed in SAP when the decision was made.")).toBeVisible();
  await main(page).getByText("MATNR=100207").click();
  const sheet = page.locator("aside").last();
  await expect(sheet.getByRole("button", { name: "Take the decision back" })).toBeVisible(NAV);
  await sheet.getByRole("button", { name: "Keep the decision" }).click();
  await expect(sheet.getByText("Give a reason to keep the decision.")).toBeVisible();
  await sheet.getByRole("textbox").fill("The edit was a typo fix");
  await sheet.getByRole("button", { name: "Keep the decision" }).click();
  await expect(toast(page, "good")).toBeVisible(NAV);
  expect(errs).toEqual([]);
});

test("runs: carried decisions, replays and stored data", async ({ page }) => {
  const errs = await go(page, "/run/b0600000-0000-4000-8000-000000000006");
  await expect(page.getByText("Shadow: nothing was changed")).toBeVisible(NAV);
  await expect(page.getByRole("heading", { name: "Replays" })).toBeVisible(NAV);
  await expect(page.getByText("Identical to the original run")).toBeVisible(NAV);
  await page.getByRole("button", { name: "More actions" }).click();
  await page.getByRole("menuitem", { name: "Replay this run" }).click();
  await expect(page.getByRole("button", { name: "Start the replay" })).toBeVisible(NAV);
  expect(errs).toEqual([]);
});

test("queues: judge one record a real issue and one not an issue", async ({ page }) => {
  const errs = await go(page, "/work/queues");
  await expect(page.getByRole("heading", { name: "Records to judge" })).toBeVisible(NAV);
  const rows = page.getByRole("checkbox", { name: "Select row" });

  await rows.nth(0).check();
  await page.getByRole("button", { name: "Real issue" }).click();
  await expect(toast(page, "good")).toBeVisible();

  await rows.nth(0).check();
  await page.getByRole("button", { name: "Not an issue" }).click();
  const dialog = page.getByRole("alertdialog");
  await dialog.getByRole("textbox").fill("The limit is intended for this customer group");
  await dialog.getByRole("button", { name: "Not an issue" }).click();
  await expect(toast(page, "good")).toBeVisible();
  expect(errs).toEqual([]);
});

test("rules: judge one sampled record and finish the sample review", async ({ page }) => {
  const errs = await go(page, "/rules?view=learned");
  await page.getByRole("button", { name: /Review a sample|Open the sample review/ }).first().click();
  const sheet = page.getByRole("dialog");
  await expect(sheet.getByText("Right to flag").first()).toBeVisible(NAV);
  await sheet.getByRole("button", { name: /Right to flag/ }).first().click();
  await expect(sheet.getByText("Records with an answer")).toBeVisible(NAV);
  expect(errs).toEqual([]);
});
