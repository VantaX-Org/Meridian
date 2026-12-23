import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { fireEvent, screen, within } from "@testing-library/react";
import { renderWithQuery } from "@/__tests__/render";
import { stubLayout } from "@/ui/testing/layout-stub";
import { AletheiaProvider, SheetHost } from "@/ui/kit";
import { SHEETS } from "@/ui/sheets";
import { CleanBoard } from "./CleanBoard";

vi.mock("next/navigation", async () => (await import("@/ui/testing/nav-store")).navigationMock);
const save = vi.hoisted(() => vi.fn());
vi.mock("@/lib/api/v2/work", async (orig) => ({ ...(await orig<typeof import("@/lib/api/v2/work")>()), saveBlob: save }));

let undo: () => void = () => undefined;
beforeEach(() => { undo = stubLayout(); window.sessionStorage.clear(); save.mockReset(); });
afterEach(() => undo());

const mount = () => {
  window.history.replaceState(null, "", "/work?fixture=1");
  renderWithQuery(<AletheiaProvider><SheetHost sheets={SHEETS} closeLabel="Close"><CleanBoard /></SheetHost></AletheiaProvider>);
};
const step = (name: string) => within(screen.getByRole("list", { name: "State of each step" })).getByText(name).closest("li")!;

describe("Clean board: download, check, apply, re-score", () => {
  it("links to the clean cycle of the chosen object", async () => {
    mount();
    const link = await screen.findByRole("link", { name: "Open the clean cycle" }, { timeout: 5000 });
    expect(link.getAttribute("href")).toMatch(/^\/work\/clean\/[a-z0-9-]+/);
    expect(link.getAttribute("title")).toBeTruthy();
    expect(screen.getByRole("button", { name: "Download workbook again" })).toBeTruthy();
  });

  it("checks the file, downloads only the 3 flagged cells, applies and moves to the new score", async () => {
    mount();
    await screen.findByRole("list", { name: "State of each step" }, { timeout: 5000 });
    expect(step("Pull").getAttribute("data-state")).not.toBe("todo");
    fireEvent.click(await screen.findByRole("button", { name: "Choose file" }, { timeout: 5000 }));
    fireEvent.change(screen.getByLabelText("Choose the cleaned file"), { target: { files: [new File(["x"], "cleaned.xlsx")] } });
    fireEvent.click(await screen.findByRole("button", { name: "Continue to review" }, { timeout: 5000 }));

    const dl = await screen.findByRole("button", { name: "Download 3 to fix" }, { timeout: 5000 });
    expect(step("Upload").textContent).toContain("39 rows ready");
    fireEvent.click(dl);
    expect(save).toHaveBeenCalledTimes(1);
    const [blob, fileName] = save.mock.calls[0] as [Blob, string];
    expect(fileName).toMatch(/_rows_to_fix\.csv$/);
    const csv = await blob.text();
    expect(csv.trim().split("\n")).toHaveLength(4);
    for (const f of ["MEINS", "BRGEW", "MAKTX"]) expect(csv).toContain(f);

    fireEvent.click(await screen.findByRole("button", { name: "Apply to PROD" }, { timeout: 5000 }));
    expect(await screen.findByText(/rows applied\. Rescoring\./, {}, { timeout: 5000 })).toBeTruthy();
    expect(step("New DQS").getAttribute("data-state")).toBe("current");
  });

  it("links to the decisions to review with their count, from the fixture summary", async () => {
    mount();
    const link = await screen.findByRole("link", { name: "Decisions to review: 4" }, { timeout: 5000 });
    expect(link.getAttribute("href")).toContain("/work/queues?review=open");
  });
});
