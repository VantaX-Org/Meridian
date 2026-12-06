import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { fireEvent, screen } from "@testing-library/react";
import { renderWithQuery } from "@/__tests__/render";
import { stubLayout } from "@/ui/testing/layout-stub";
import { AletheiaProvider } from "@/ui/kit";
import { provedRules } from "@/lib/api/v2/object";
import { Rule } from "./Rule";

vi.mock("next/navigation", async () => (await import("@/ui/testing/nav-store")).navigationMock);
const can = vi.hoisted(() => ({ export: true }));
vi.mock("@/ui/screens/admin/common", async (orig) => ({ ...(await orig<Record<string, unknown>>()), useCan: () => (p: string) => (p === "export" ? can.export : true) }));
const dl = vi.hoisted(() => vi.fn(async () => "meridian-reconciliation.xlsx"));
vi.mock("@/lib/api/v2/object", async (orig) => ({ ...(await orig<typeof import("@/lib/api/v2/object")>()), downloadReconciliationWorkbook: dl }));

let undo: () => void = () => undefined;
beforeEach(() => { undo = stubLayout(); can.export = true; dl.mockClear(); window.history.replaceState(null, "", "/rules/MM142?fixture=1&tab=prove"); });
afterEach(() => undo());

describe("Prove in SAP tab", () => {
  it("shows the SE16 selection, notes the rule as proved and downloads the reconciliation workbook", async () => {
    renderWithQuery(<AletheiaProvider><Rule id="MM142" /></AletheiaProvider>);
    expect(await screen.findByRole("group", { name: "SE16 selection" }, { timeout: 5000 })).toBeTruthy();
    expect(screen.getByText("Five failing records")).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: "Download the reconciliation workbook" }));
    expect(dl).toHaveBeenCalledWith(expect.any(String), 10);
    expect(provedRules((dl.mock.calls[0] as unknown as [string])[0])).toContain("MM142");
    expect(await screen.findByText("Saved meridian-reconciliation.xlsx.")).toBeTruthy();
  });

  it("hides the download without the export permission", async () => {
    can.export = false;
    renderWithQuery(<AletheiaProvider><Rule id="MM142" /></AletheiaProvider>);
    expect(await screen.findByText("Five failing records", {}, { timeout: 5000 })).toBeTruthy();
    expect(screen.queryByRole("button", { name: "Download the reconciliation workbook" })).toBeNull();
  });
});
