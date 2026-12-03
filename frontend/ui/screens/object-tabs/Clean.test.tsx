import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { fireEvent, screen, waitFor, within } from "@testing-library/react";
import { renderWithQuery } from "@/__tests__/render";
import { stubLayout } from "@/ui/testing/layout-stub";
import { AletheiaProvider, ToastHost } from "@/ui/kit";
import { Screen } from "./Screen";

const dl = vi.hoisted(() => ({ fn: vi.fn() }));
vi.mock("@/lib/api/next/runs", async (orig) => ({ ...(await orig<typeof import("@/lib/api/next/runs")>()), downloadCleaningWorkbook: dl.fn }));
vi.mock("next/navigation", async () => (await import("@/ui/testing/nav-store")).navigationMock);
vi.mock("@/context/auth-context", () => ({ useAuth: () => ({ user: null, logout: () => undefined }) }));

const at = (q = "") => window.history.replaceState(null, "", `/o/ecc-production/material-master/clean?fixture=1${q}`);
const view = () => renderWithQuery(
  <AletheiaProvider><ToastHost><Screen tab="clean" system="ecc-production" module="material-master" /></ToastHost></AletheiaProvider>,
);

let undo: () => void = () => undefined;
beforeEach(() => {
  dl.fn.mockReset().mockResolvedValue(undefined);
  undo = stubLayout();
  window.sessionStorage.clear();
  at();
});
afterEach(() => undo());

describe("Clean stepper", () => {
  it("fix step splits records between auto-clean and Excel and lists the fixes with code and text", async () => {
    view();
    expect(await screen.findByRole("img", { name: /\d+ by auto-clean, \d+ in Excel/ })).toBeTruthy();
    const list = screen.getByRole("list", { name: "Fixes Meridian can apply" });
    const items = within(list).getAllByRole("listitem");
    expect(items.length).toBeGreaterThan(0);
    for (const li of items) {
      expect(li.querySelector("code.mx-code")?.textContent?.length).toBeGreaterThan(0);
      expect(li.textContent?.replace(li.querySelector("code")?.textContent ?? "", "").trim().length).toBeGreaterThan(0);
    }
  });

  it("links review to the proposed fixes and says plainly that owner tracking is missing", async () => {
    view();
    await screen.findByRole("list", { name: "Fixes Meridian can apply" });
    const review = screen.getByRole("link", { name: "Review changes first" }).getAttribute("href") ?? "";
    expect(review).toMatch(/\/fixes\?/);
    expect(review).toMatch(/filter=proposed/);
    expect(screen.getByText("No workbook tracking per country owner yet")).toBeTruthy();
    expect(screen.getByTestId("clean-aletheia").textContent).toMatch(/Aletheia/);
  });

  it("export step offers the workbook and links forward to fix", async () => {
    at("&step=export");
    view();
    fireEvent.click(await screen.findByRole("button", { name: "Download workbook" }));
    expect(screen.getByRole("link", { name: "Next: Fix" }).getAttribute("href")).not.toMatch(/step=/);
  });

  it("import step shows the import sheet and links back to fix", async () => {
    at("&step=import");
    view();
    expect((await screen.findAllByText("Import workbooks")).length).toBeGreaterThan(0);
    expect(screen.getByRole("link", { name: "Back: Fix" }).getAttribute("href")).toMatch(/\/clean/);
    expect(screen.queryByRole("link", { name: /^Next:/ })).toBeNull();
  });

  it("fix step links back to export and on to import", async () => {
    view();
    await screen.findByRole("list", { name: "Fixes Meridian can apply" });
    expect(screen.getByRole("link", { name: "Back: Export to Excel" }).getAttribute("href")).toMatch(/step=export/);
    expect(screen.getByRole("link", { name: "Next: Import workbooks" }).getAttribute("href")).toMatch(/step=import/);
  });
  // Runs last: the fixture accepts the proposals, so later renders have nothing left to auto-clean.
  it("asks before applying auto-clean and reports the result", async () => {
    view();
    await screen.findByRole("list", { name: "Fixes Meridian can apply" });
    const apply = screen.getByRole("button", { name: "Apply auto-clean" }) as HTMLButtonElement;
    await waitFor(() => expect(apply.disabled).toBe(false));
    fireEvent.click(apply);
    const dialog = await screen.findByRole("alertdialog");
    expect(within(dialog).getByText(/^Apply auto-clean to \d+ records\?$/)).toBeTruthy();
    fireEvent.click(within(dialog).getByRole("button", { name: "Apply auto-clean" }));
    expect(await screen.findByText(/^Auto-clean applied to \d+ rules\.$/)).toBeTruthy();
  });

});
