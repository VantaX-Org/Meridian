import { expect, test, type Page } from "@playwright/test";

/**
 * Academy learner UI (B2), fixture mode: every learner route is captured desktop and phone, light and dark; the pass flow
 * runs course, transcript, attest task, check, exam, certificate; the fail flow shows the cooldown.
 * Fixture state lives in the page, so each flow stays inside one page load and navigates by clicks.
 */
test.beforeEach(async ({ page, baseURL }) => {
  await page.context().addCookies([{ name: "mn_session", value: "1", url: baseURL ?? "http://localhost:3000" }]);
  await page.route("**/api/v1/**", (route) => route.fulfill({ status: 404, contentType: "application/json", body: "{}" }));
});

async function open(page: Page, path: string) {
  await page.goto(`${path}${path.includes("?") ? "&" : "?"}fixture=1`, { timeout: 90_000 });
  await page.waitForLoadState("networkidle");
}

const ROUTES = ["/learn", "/learn/mer-101", "/learn/mer-102/mer-102-02", "/learn/mer-101/exam", "/learn/certificates/none"];
const VIEWS = [
  { name: "desktop", size: { width: 1280, height: 900 } },
  { name: "phone", size: { width: 390, height: 844 } },
];

for (const v of VIEWS) {
  for (const scheme of ["light", "dark"] as const) {
    test.describe(`${v.name} ${scheme}`, () => {
      test.use({ viewport: v.size, colorScheme: scheme });
      for (const route of ROUTES) {
        test(`screenshot ${route}`, async ({ page }, info) => {
          await open(page, route);
          await expect(page.locator("main, .mx-col").first()).toBeVisible();
          await page.screenshot({ path: info.outputPath(`${route.replace(/\W+/g, "_")}-${v.name}-${scheme}.png`), fullPage: true });
        });
      }
    });
  }
}

test("every learner button has a title", async ({ page }) => {
  for (const route of ROUTES) {
    await open(page, route);
    const bare = await page.$$eval("main button:not([role=tab]), main a.mx-btn", (els) => els.filter((e) => !e.getAttribute("title") && !e.getAttribute("aria-label")).map((e) => e.outerHTML.slice(0, 100)));
    expect(bare, route).toEqual([]);
  }
});

/** Answers the exam in the fixture bank by reading each prompt; `right` false leaves every question wrong. */
async function answerExam(page: Page, right: boolean) {
  const pick = async (name: string) => { await page.getByLabel(name, { exact: true }).check(); };
  for (let n = 0; n < 5; n++) {
    const text = await page.getByRole("group", { name: /^Question \d of 5/ }).innerText();
    if (text.includes("supplier appears twice")) await pick(right ? "Compare the tax number and bank details" : "Keep both and ignore it");
    else if (text.includes("mandatory before a material")) { await pick("Base unit of measure"); if (right) await pick("Material group"); else await pick("Photo of the part"); }
    else if (text.includes("score of 78")) await pick(right ? "Decline and send the open findings back to the owners" : "Sign off with a note");
    else if (text.includes("clean cycle in order")) {
      const slide = async (item: string, dir: "up" | "down") => {
        const b = page.getByRole("button", { name: new RegExp(`^Move ${dir}: ${item}`) });
        while (await b.isEnabled()) await b.click();
      };
      // Right order is pull, clean, upload: push upload last and pull first. Wrong: upload first.
      if (right) { await slide("Upload and rescore", "down"); await slide("Pull the data", "up"); } else await slide("Upload and rescore", "up");
    }
    else if (text.includes("Who owns a finding")) await pick(right ? "The data owner for customers" : "Nobody");
    if (n < 4) await page.getByRole("button", { name: "Next", exact: true }).click();
  }
}

test("pass flow: course, transcript, task, check, exam, certificate card", async ({ page }) => {
  await open(page, "/learn");
  await page.getByRole("link", { name: "Resume" }).click();
  await page.getByRole("button", { name: "I have read the transcript" }).click();
  await page.getByLabel("I cleaned and uploaded the practice workbook.").check();
  await page.getByRole("button", { name: "Confirm" }).click();
  await page.getByRole("button", { name: "Start check" }).click();
  for (const o of ["How ready the data is", "On the object card", "A rule, a record and an owner"]) await page.getByLabel(o, { exact: true }).check();
  await page.getByRole("button", { name: "Submit answers" }).click();
  await expect(page.getByText(/3 of 3 right/)).toBeVisible();
  await page.getByRole("link", { name: "Go to the final assessment" }).click();
  await page.getByRole("button", { name: "Start final assessment" }).click();
  await page.getByRole("button", { name: "Start", exact: true }).click();
  await answerExam(page, true);
  await page.getByRole("button", { name: "Submit assessment" }).click();
  await expect(page.getByText(/Passed/).first()).toBeVisible({ timeout: 15_000 });
  await expect(page.getByText(/MER-101-\d+|MER-\d{4}-\d+/).first()).toBeVisible();
  await page.screenshot({ path: test.info().outputPath("pass-result.png"), fullPage: true });
});

test("fail flow shows the cooldown", async ({ page }) => {
  await open(page, "/learn/mer-101");
  await page.getByRole("button", { name: "Start final assessment" }).click();
  await page.getByRole("button", { name: "Start", exact: true }).click();
  await answerExam(page, false);
  await page.getByRole("button", { name: "Submit assessment" }).click();
  await page.getByRole("button", { name: "Submit anyway" }).click({ timeout: 1500 }).catch(() => undefined);
  await expect(page.getByText(/You can retake this at/).first()).toBeVisible({ timeout: 15_000 });
  await page.screenshot({ path: test.info().outputPath("fail-result.png"), fullPage: true });
});
